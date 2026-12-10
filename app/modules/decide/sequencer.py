import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.exceptions import PayloadMismatchError, StaleSeqError
from app.store.models import CachedResponse, SessionState

Processor = Callable[[], Awaitable[tuple[int, dict[str, Any]]]]


def canonicalize_payload(event: dict[str, Any]) -> str:
    return json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _check_duplicate(session: SessionState, seq: int, canonical: str) -> tuple[int, dict[str, Any]] | None:
    cached = session.processed.get(seq)
    if cached is None:
        return None
    if cached.payload_canonical != canonical:
        raise PayloadMismatchError(str(seq))
    return cached.status_code, cached.body


async def run_in_sequence(
    session: SessionState,
    event: dict[str, Any],
    processor: Processor,
) -> tuple[int, dict[str, Any]]:
    seq: int = event["seq"]
    canonical = canonicalize_payload(event)
    loop = asyncio.get_running_loop()

    # Phase 1: Wait for turn (condition releases its lock during await)
    async with session.condition:
        dup = _check_duplicate(session, seq, canonical)
        if dup is not None:
            return dup

        if seq in session.skipped_seqs or (
            seq < session.next_expected_seq and session.in_flight_seq != seq
        ):
            raise StaleSeqError(str(seq))

        session.waiting_counts[seq] = session.waiting_counts.get(seq, 0) + 1
        session.condition.notify_all()
        deadline: float | None = None

        try:
            while True:
                dup = _check_duplicate(session, seq, canonical)
                if dup is not None:
                    return dup

                if seq in session.skipped_seqs or (
                    seq < session.next_expected_seq and session.in_flight_seq != seq
                ):
                    raise StaleSeqError(str(seq))

                # Our turn to execute
                if seq == session.next_expected_seq and session.in_flight_seq is None:
                    session.in_flight_seq = seq
                    break

                # An earlier (or same) event is actively running; wait without aging gap timer
                if session.in_flight_seq is not None:
                    deadline = None
                    await session.condition.wait()
                    continue

                # Only the lowest buffered seq owns the gap timeout
                lowest_waiting = min(session.waiting_counts)
                if seq != lowest_waiting:
                    deadline = None
                    await session.condition.wait()
                    continue

                if deadline is None:
                    deadline = loop.time() + (session.gap_timeout_ms / 1000.0)

                remaining = deadline - loop.time()
                if remaining <= 0:
                    for missing_seq in range(session.next_expected_seq, seq):
                        session.skipped_seqs.add(missing_seq)
                    session.next_expected_seq = seq
                    session.in_flight_seq = seq
                    break

                try:
                    await asyncio.wait_for(session.condition.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    pass
        finally:
            remaining_waiters = session.waiting_counts.get(seq, 1) - 1
            if remaining_waiters <= 0:
                session.waiting_counts.pop(seq, None)
            else:
                session.waiting_counts[seq] = remaining_waiters

    # Phase 2: Execute outside lock (allows async LLM compile without blocking duplicates/waiters)
    completed = False
    try:
        status_code, body = await processor()
        completed = True
    finally:
        async with session.condition:
            if completed:
                session.processed[seq] = CachedResponse(
                    payload_canonical=canonical,
                    status_code=status_code,
                    body=body,
                )
                session.next_expected_seq = seq + 1
            session.in_flight_seq = None
            session.condition.notify_all()

    return status_code, body