from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from app.core.constants import DHAKA_TZ, MONEY_OUT_TYPES
from app.store.models import SessionState

OUTGOING_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _typed_val(value: Any) -> tuple[type, Any]:
    return (type(value), value)


def _get_path(obj: dict[str, Any], path: str) -> Any:
    cur: Any = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


@dataclass(frozen=True)
class WindowSpec:
    event_types: frozenset[str]
    key_path: str
    window_mins: int
    agg: str  # "count" | "sum" | "max" | "distinct"
    value_path: str | None = None
    include_current: bool = False
    predicate: Callable[[dict[str, Any]], bool] | None = None


@dataclass(frozen=True)
class LatestSpec:
    event_types: frozenset[str]
    key_path: str
    mode: str  # "mins_since" | "field"
    value_path: str | None = None
    predicate: Callable[[dict[str, Any]], bool] | None = None


WINDOW_SPECS: dict[str, WindowSpec] = {
    "f.agents_90m": WindowSpec(
        frozenset({"MFS_CASHOUT"}), "account_id", 90, "distinct", "agent_id", include_current=True
    ),
    "f.bills_20m": WindowSpec(frozenset({"BILL_PAY"}), "account_id", 20, "count"),
    "f.card_30m": WindowSpec(frozenset({"CARD_TXN"}), "card_id", 30, "count"),
    "f.card_cnt_5m": WindowSpec(frozenset({"CARD_TXN"}), "card_id", 5, "count"),
    "f.card_count_10m": WindowSpec(frozenset({"CARD_TXN"}), "card_id", 10, "count"),
    "f.card_max_120m": WindowSpec(
        frozenset({"CARD_TXN"}), "card_id", 120, "max", "amount", include_current=True
    ),
    "f.card_max_30m": WindowSpec(frozenset({"CARD_TXN"}), "card_id", 30, "max", "amount"),
    "f.card_txn_15m": WindowSpec(frozenset({"CARD_TXN"}), "card_id", 15, "count"),
    "f.cash_count_60m": WindowSpec(frozenset({"MFS_CASHOUT"}), "customer.id", 60, "count"),
    "f.cash_max_45m": WindowSpec(frozenset({"MFS_CASHOUT"}), "account_id", 45, "max", "amount"),
    "f.cashouts_10m": WindowSpec(frozenset({"MFS_CASHOUT"}), "account_id", 10, "count"),
    "f.cp_senders_30m": WindowSpec(
        frozenset({"TRANSFER"}),
        "counterparty.account_id",
        30,
        "distinct",
        "account_id",
        include_current=True,
    ),
    "f.cust_amt_60m": WindowSpec(
        frozenset({"TRANSFER", "LOGIN"}), "customer.id", 60, "sum", "amount"
    ),
    "f.dev_big_60m": WindowSpec(
        frozenset({"TRANSFER", "MFS_CASHOUT"}),
        "device_id",
        60,
        "count",
        predicate=lambda e: _is_int(e.get("amount")) and e["amount"] >= 10000,
    ),
    "f.dev_fail_30m": WindowSpec(
        frozenset({"LOGIN"}),
        "device_id",
        30,
        "count",
        predicate=lambda e: e.get("success") is False,
    ),
    "f.dev_people_60m": WindowSpec(
        frozenset({"LOGIN", "TRANSFER"}), "device_id", 60, "distinct", "customer.id"
    ),
    "f.devices_60m": WindowSpec(
        frozenset({"LOGIN"}), "customer.id", 60, "distinct", "device_id"
    ),
    "f.failed_25m": WindowSpec(
        frozenset({"LOGIN"}),
        "customer.id",
        25,
        "count",
        predicate=lambda e: e.get("success") is False,
    ),
    "f.failed_logins_20m": WindowSpec(
        frozenset({"LOGIN"}),
        "customer.id",
        20,
        "count",
        predicate=lambda e: e.get("success") is False,
    ),
    "f.failed_logins_30m": WindowSpec(
        frozenset({"LOGIN"}),
        "customer.id",
        30,
        "count",
        predicate=lambda e: e.get("success") is False,
    ),
    "f.failed_logins_45m": WindowSpec(
        frozenset({"LOGIN"}),
        "customer.id",
        45,
        "count",
        predicate=lambda e: e.get("success") is False,
    ),
    "f.failed_logins_60m": WindowSpec(
        frozenset({"LOGIN"}),
        "customer.id",
        60,
        "count",
        predicate=lambda e: e.get("success") is False,
    ),
    "f.out_cnt_60m": WindowSpec(OUTGOING_TYPES, "account_id", 60, "count"),
    "f.out_count_10m": WindowSpec(OUTGOING_TYPES, "account_id", 10, "count"),
    "f.out_count_15m": WindowSpec(OUTGOING_TYPES, "account_id", 15, "count"),
    "f.out_count_20m": WindowSpec(OUTGOING_TYPES, "account_id", 20, "count"),
    "f.out_count_25m": WindowSpec(OUTGOING_TYPES, "account_id", 25, "count"),
    "f.out_count_30m": WindowSpec(OUTGOING_TYPES, "account_id", 30, "count"),
    "f.out_new_sum_90m": WindowSpec(
        frozenset({"TRANSFER"}),
        "account_id",
        90,
        "sum",
        "amount",
        predicate=lambda e: _get_path(e, "counterparty.first_seen") is None,
    ),
    "f.out_sum_30m_inc": WindowSpec(
        OUTGOING_TYPES, "account_id", 30, "sum", "amount", include_current=True
    ),
    "f.out_sum_15m": WindowSpec(OUTGOING_TYPES, "account_id", 15, "sum", "amount"),
    "f.out_sum_30m": WindowSpec(OUTGOING_TYPES, "account_id", 30, "sum", "amount"),
    "f.out_sum_60m": WindowSpec(OUTGOING_TYPES, "account_id", 60, "sum", "amount"),
    "f.out_sum_90m": WindowSpec(OUTGOING_TYPES, "account_id", 90, "sum", "amount"),
    "f.payers_60m": WindowSpec(
        frozenset({"TRANSFER"}), "counterparty.account_id", 60, "distinct", "account_id"
    ),
    "f.senders_15m": WindowSpec(
        frozenset({"TRANSFER"}),
        "counterparty.account_id",
        15,
        "distinct",
        "account_id",
        include_current=True,
    ),
    "f.senders_to_cp_60m": WindowSpec(
        frozenset({"TRANSFER"}),
        "counterparty.account_id",
        60,
        "distinct",
        "account_id",
        include_current=True,
    ),
    "f.small_card_10m": WindowSpec(
        frozenset({"CARD_TXN"}),
        "card_id",
        10,
        "count",
        predicate=lambda e: _is_int(e.get("amount")) and e["amount"] <= 100,
    ),
    "f.tr_max_60m": WindowSpec(frozenset({"TRANSFER"}), "account_id", 60, "max", "amount"),
}

LATEST_SPECS: dict[str, LatestSpec] = {
    "f.last_memo": LatestSpec(frozenset({"TRANSFER"}), "account_id", "field", "memo"),
    "f.last_out_memo": LatestSpec(
        frozenset({"TRANSFER", "MFS_CASHOUT"}), "account_id", "field", "memo"
    ),
    "f.last_reset_method": LatestSpec(
        frozenset({"PASSWORD_RESET"}), "customer.id", "field", "method"
    ),
    "f.mins_since_device_change": LatestSpec(
        frozenset({"DEVICE_CHANGE"}), "customer.id", "mins_since"
    ),
    "f.mins_since_fail": LatestSpec(
        frozenset({"LOGIN"}),
        "customer.id",
        "mins_since",
        predicate=lambda e: e.get("success") is False,
    ),
    "f.mins_since_login": LatestSpec(
        frozenset({"LOGIN"}),
        "customer.id",
        "mins_since",
        predicate=lambda e: e.get("success") is True,
    ),
    "f.mins_since_out": LatestSpec(OUTGOING_TYPES, "account_id", "mins_since"),
    "f.mins_since_reset": LatestSpec(
        frozenset({"PASSWORD_RESET"}), "customer.id", "mins_since"
    ),
    "f.mins_since_sim_swap": LatestSpec(
        frozenset({"SIM_SWAP"}), "customer.id", "mins_since"
    ),
    "f.new_device": LatestSpec(
        frozenset({"DEVICE_CHANGE"}), "customer.id", "field", "new_device_id"
    ),
}


def _eval_window(
    session: SessionState, event: dict[str, Any], ts: datetime, spec: WindowSpec
) -> int | None:
    cur_key = _get_path(event, spec.key_path)
    if cur_key is None:
        return None

    cur_typed = _typed_val(cur_key)
    cutoff = ts - timedelta(minutes=spec.window_mins)
    matched: list[dict[str, Any]] = []

    for entry in session.history:
        if entry.ts < cutoff or entry.ts > ts:
            continue
        if entry.event.get("type") not in spec.event_types:
            continue
        ev_key = _get_path(entry.event, spec.key_path)
        if ev_key is None or _typed_val(ev_key) != cur_typed:
            continue
        if spec.predicate and not spec.predicate(entry.event):
            continue
        matched.append(entry.event)

    if spec.include_current:
        if event.get("type") in spec.event_types and (
            not spec.predicate or spec.predicate(event)
        ):
            matched.append(event)

    if spec.agg == "count":
        return len(matched)

    if spec.agg == "sum":
        assert spec.value_path is not None
        total = 0
        for ev in matched:
            val = _get_path(ev, spec.value_path)
            if _is_int(val):
                total += val
        return total

    if spec.agg == "max":
        assert spec.value_path is not None
        vals = [
            val
            for ev in matched
            if _is_int(val := _get_path(ev, spec.value_path))
        ]
        return max(vals) if vals else None

    if spec.agg == "distinct":
        assert spec.value_path is not None
        distinct_vals = {
            _typed_val(val)
            for ev in matched
            if (val := _get_path(ev, spec.value_path)) is not None
        }
        return len(distinct_vals)

    return None


def _eval_latest(
    session: SessionState, event: dict[str, Any], ts: datetime, spec: LatestSpec
) -> Any:
    cur_key = _get_path(event, spec.key_path)
    if cur_key is None:
        return None

    cur_typed = _typed_val(cur_key)
    for entry in reversed(session.history):
        if entry.event.get("type") not in spec.event_types:
            continue
        ev_key = _get_path(entry.event, spec.key_path)
        if ev_key is None or _typed_val(ev_key) != cur_typed:
            continue
        if spec.predicate and not spec.predicate(entry.event):
            continue

        if spec.mode == "mins_since":
            return int((ts - entry.ts).total_seconds()) // 60
        assert spec.value_path is not None
        return _get_path(entry.event, spec.value_path)

    return None


def _eval_builtin(
    session: SessionState, event: dict[str, Any], ts: datetime, name: str
) -> Any:
    ev_type = event["type"]
    is_money_out = ev_type in MONEY_OUT_TYPES

    if name == "account.balance":
        return session.accounts[event["account_id"]].balance if is_money_out else None

    if name == "txn.hour":
        return ts.astimezone(DHAKA_TZ).hour if is_money_out else None

    if name == "txn.geo_is_home":
        if not is_money_out or event.get("geo") is None:
            return None
        return event["geo"] == event["customer"]["home_geo"]

    if name == "txn.amount_pct_of_monthly_avg":
        if not is_money_out:
            return None
        avg_out = max(1, event["customer"]["avg_monthly_out"])
        return (event["amount"] * 100) // avg_out

    if ev_type != "TRANSFER":
        return None

    cp = event["counterparty"]

    if name == "counterparty.is_new":
        return cp["first_seen"] is None

    if name == "counterparty.first_seen_days":
        if cp["first_seen"] is None:
            return None
        first_date = date.fromisoformat(cp["first_seen"])
        return (ts.astimezone(DHAKA_TZ).date() - first_date).days

    if name == "counterparty.confirmed_fraud":
        return cp["account_id"] in session.confirmed_fraud_payees

    if name == "counterparty.mins_since_beneficiary_add":
        cust_typed = _typed_val(event["customer"]["id"])
        cp_typed = _typed_val(cp["account_id"])
        for entry in reversed(session.history):
            if entry.event.get("type") != "BENEFICIARY_ADD":
                continue
            ev_cust = _get_path(entry.event, "customer.id")
            ev_ben = _get_path(entry.event, "beneficiary.account_id")
            if (
                ev_cust is not None
                and ev_ben is not None
                and _typed_val(ev_cust) == cust_typed
                and _typed_val(ev_ben) == cp_typed
            ):
                return int((ts - entry.ts).total_seconds()) // 60
        return None

    return None


def compute_fact(
    session: SessionState, event: dict[str, Any], ts: datetime, name: str
) -> Any:
    if name in WINDOW_SPECS:
        return _eval_window(session, event, ts, WINDOW_SPECS[name])
    if name in LATEST_SPECS:
        return _eval_latest(session, event, ts, LATEST_SPECS[name])
    if name.startswith("event."):
        return _get_path(event, name[6:])
    return _eval_builtin(session, event, ts, name)


def compute_facts(
    session: SessionState,
    event: dict[str, Any],
    ts: datetime,
    fact_names: list[str],
) -> dict[str, Any]:
    return {name: compute_fact(session, event, ts, name) for name in fact_names}