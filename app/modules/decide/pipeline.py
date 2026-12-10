from datetime import datetime
from typing import Any

from app.core.constants import ACK_BODY, DHAKA_TZ, MONEY_IN_TYPES, MONEY_TYPES
from app.modules.decide.engine import evaluate_ruleset
from app.store.models import HistoryEntry, HoldRecord, SessionState


def _format_fact_val(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if val is None:
        return "null"
    return str(val)


def _build_explanation(
    decision: str,
    reason_codes: list[str],
    matched_rules: list[str],
    facts: dict[str, Any] | None = None,
) -> str:
    reasons = ", ".join(reason_codes)
    if matched_rules:
        base = f"{decision} by {', '.join(matched_rules)} ({reasons})"
    else:
        base = f"{decision} ({reasons})"

    if facts:
        fact_str = ", ".join(f"{k}={_format_fact_val(v)}" for k, v in facts.items())
        return f"{base}; facts: {fact_str}."
    return f"{base}."


def _record_history(session: SessionState, event: dict[str, Any], ts: datetime) -> None:
    entry = HistoryEntry(seq=event["seq"], ts=ts, event=event)
    session.history.append(entry)
    session.history_by_seq[entry.seq] = entry


def _handle_analyst_verdict(session: SessionState, event: dict[str, Any]) -> None:
    ref_seq: int = event["ref_seq"]
    verdict: str = event["verdict"]

    hold = session.holds.get(ref_seq)
    if hold is not None and not hold.resolved:
        hold.resolved = True
        if verdict == "FRAUD":
            session.accounts[hold.account_id].balance += hold.amount
        elif verdict == "LEGIT":
            if hold.rail == "INTERNAL" and hold.counterparty_account_id:
                session.accounts[hold.counterparty_account_id].balance += hold.amount

    if verdict == "FRAUD":
        ref_entry = session.history_by_seq.get(ref_seq)
        if ref_entry is not None and ref_entry.event.get("type") == "TRANSFER":
            session.confirmed_fraud_payees.add(ref_entry.event["counterparty"]["account_id"])


def process_event(session: SessionState, event: dict[str, Any], ts: datetime) -> dict[str, Any]:
    event_type: str = event["type"]

    if event_type not in MONEY_TYPES:
        if event_type == "ANALYST_VERDICT":
            _handle_analyst_verdict(session, event)
        _record_history(session, event, ts)
        return dict(ACK_BODY)

    account = session.accounts[event["account_id"]]
    amount: int = event["amount"]

    # Step 1: Money coming in (always credited, even if frozen; skips rules)
    if event_type in MONEY_IN_TYPES:
        account.balance += amount
        _record_history(session, event, ts)
        return {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": account.balance,
            "explanation": _build_explanation("APPROVE", ["NONE"], []),
        }

    # Step 2: Frozen account
    if account.frozen:
        _record_history(session, event, ts)
        return {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": account.balance,
            "explanation": _build_explanation("DECLINE", ["ACCOUNT_FROZEN"], []),
        }

    # Step 3: Insufficient funds
    if account.balance < amount:
        _record_history(session, event, ts)
        return {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": account.balance,
            "explanation": _build_explanation("DECLINE", ["INSUFFICIENT_FUNDS"], []),
        }

    # Step 4: Rule engine
    result = evaluate_ruleset(session.ruleset, session, event, ts)
    decision = result.decision
    reason_codes = result.reason_codes
    matched_rules = result.matched_rules

    # Step 5: Hold capacity (counted per Dhaka clock hour of the held event's ts)
    if decision == "HOLD":
        hour_key = ts.astimezone(DHAKA_TZ).strftime("%Y-%m-%dT%H")
        used = session.holds_per_hour.get(hour_key, 0)
        if used >= session.hold_capacity_per_hour:
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
        else:
            session.holds_per_hour[hour_key] = used + 1

    # Step 6: Freeze
    actions: list[dict[str, str]] = []
    if decision == "DECLINE" and result.should_freeze:
        account.frozen = True
        actions = [{"type": "FREEZE", "account_id": account.account_id}]

    # Step 7: Apply ledger effect and record history
    if decision == "APPROVE":
        account.balance -= amount
        if event_type == "TRANSFER" and event["rail"] == "INTERNAL":
            session.accounts[event["counterparty"]["account_id"]].balance += amount
    elif decision == "HOLD":
        account.balance -= amount
        session.holds[event["seq"]] = HoldRecord(
            seq=event["seq"],
            account_id=account.account_id,
            amount=amount,
            rail=event.get("rail"),
            counterparty_account_id=(
                event["counterparty"]["account_id"] if event_type == "TRANSFER" else None
            ),
        )

    _record_history(session, event, ts)

    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_rules,
        "actions": actions,
        "balance_after": account.balance,
        "facts": result.facts,
        "explanation": _build_explanation(decision, reason_codes, matched_rules, result.facts),
    }