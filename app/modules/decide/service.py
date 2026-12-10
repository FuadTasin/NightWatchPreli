from datetime import datetime
from typing import Any

from app.ai.compiler import compile_ruleset
from app.core.constants import ACK_BODY
from app.core.exceptions import CompilationFailedError, PayloadMismatchError
from app.modules.decide.pipeline import process_event
from app.modules.decide.sequencer import canonicalize_payload, run_in_sequence
from app.modules.decide.validator import (
    parse_raw_json,
    validate_event_structure,
    validate_session_and_accounts,
)
from app.store.models import (
    AccountState,
    CachedResponse,
    CompiledRuleset,
    HistoryEntry,
    SessionState,
)
from app.store.session_store import session_store


async def _handle_session_start(
    event: dict[str, Any], ts: datetime
) -> tuple[int, dict[str, Any]]:
    session_id: str = event["session_id"]
    seq: int = event["seq"]
    canonical = canonicalize_payload(event)

    existing = await session_store.get(session_id)
    if existing is not None:
        cached = existing.processed.get(seq)
        if cached is not None:
            if cached.payload_canonical != canonical:
                raise PayloadMismatchError(str(seq))
            return cached.status_code, cached.body
        raise PayloadMismatchError(str(seq))

    cfg = event["config"]
    raw_rules = cfg["rules"]
    default = raw_rules["default"]

    try:
        ruleset = await compile_ruleset(raw_rules)
        status_code = 200
        body: dict[str, Any] = dict(ACK_BODY)
    except CompilationFailedError:
        ruleset = CompiledRuleset(
            version=raw_rules["version"],
            default_decision=default["decision"],
            default_reason=default["reason"],
            rules=[],
            required_facts=[],
        )
        status_code = 422
        body = {"error": "COMPILATION_FAILED"}

    accounts = {
        acc["account_id"]: AccountState(
            account_id=acc["account_id"],
            customer_id=acc["customer_id"],
            balance=acc["balance"],
        )
        for acc in cfg["accounts"]
    }

    session = SessionState(
        session_id=session_id,
        night_start=datetime.fromisoformat(cfg["night_start"]),
        night_end=datetime.fromisoformat(cfg["night_end"]),
        hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
        gap_timeout_ms=cfg["gap_timeout_ms"],
        accounts=accounts,
        ruleset=ruleset,
        next_expected_seq=seq + 1,
    )

    entry = HistoryEntry(seq=seq, ts=ts, event=event)
    session.history.append(entry)
    session.history_by_seq[seq] = entry
    session.processed[seq] = CachedResponse(
        payload_canonical=canonical,
        status_code=status_code,
        body=body,
    )

    await session_store.put(session)
    return status_code, body


async def handle_decide(raw_body: bytes) -> tuple[int, dict[str, Any]]:
    event = parse_raw_json(raw_body)
    ts = validate_event_structure(event)

    if event["type"] == "SESSION_START":
        return await _handle_session_start(event, ts)

    session = await session_store.get(event["session_id"])
    validate_session_and_accounts(event, session)
    assert session is not None

    async def _execute() -> tuple[int, dict[str, Any]]:
        if event["type"] == "RULES_UPDATE":
            try:
                session.ruleset = await compile_ruleset(event["rules"])
            except CompilationFailedError:
                return 422, {"error": "COMPILATION_FAILED"}
        return 200, process_event(session, event, ts)

    return await run_in_sequence(session, event, _execute)