import json
import re
from datetime import date, datetime
from typing import Any

from app.core.constants import (
    AGE_BANDS,
    ENTRY_MODES,
    EVENT_TYPES,
    MONEY_TYPES,
    RAILS,
    SEGMENTS,
    VERDICTS,
)
from app.core.exceptions import (
    InvalidFieldError,
    MalformedJsonError,
    MissingFieldError,
    UnknownAccountError,
    UnknownSessionError,
    UnknownTypeError,
)
from app.store.models import SessionState

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require(obj: dict[str, Any], key: str) -> Any:
    if key not in obj or obj[key] is None:
        raise MissingFieldError(key)
    return obj[key]


def _require_str(obj: dict[str, Any], key: str) -> str:
    val = _require(obj, key)
    if not isinstance(val, str):
        raise InvalidFieldError(key)
    return val


def _require_int(obj: dict[str, Any], key: str, *, min_val: int | None = None) -> int:
    val = _require(obj, key)
    if not _is_int(val):
        raise InvalidFieldError(key)
    if min_val is not None and val < min_val:
        raise InvalidFieldError(key)
    return val


def _require_bool(obj: dict[str, Any], key: str) -> bool:
    val = _require(obj, key)
    if not isinstance(val, bool):
        raise InvalidFieldError(key)
    return val


def _require_enum(obj: dict[str, Any], key: str, allowed: frozenset[str]) -> str:
    val = _require_str(obj, key)
    if val not in allowed:
        raise InvalidFieldError(key)
    return val


def _require_dict(obj: dict[str, Any], key: str) -> dict[str, Any]:
    val = _require(obj, key)
    if not isinstance(val, dict):
        raise InvalidFieldError(key)
    return val


def _require_ts(obj: dict[str, Any], key: str) -> datetime:
    val = _require_str(obj, key)
    if not _TS_RE.match(val):
        raise InvalidFieldError(key)
    try:
        return datetime.fromisoformat(val)
    except ValueError as exc:
        raise InvalidFieldError(key) from exc


def _validate_optional_memo(obj: dict[str, Any]) -> None:
    if "memo" in obj and obj["memo"] is not None and not isinstance(obj["memo"], str):
        raise InvalidFieldError("memo")


def _validate_customer(obj: dict[str, Any]) -> None:
    cust = _require_dict(obj, "customer")
    _require_str(cust, "id")
    _require_enum(cust, "segment", SEGMENTS)
    _require_enum(cust, "age_band", AGE_BANDS)
    _require_int(cust, "account_age_days", min_val=0)
    _require_int(cust, "last_active_days", min_val=0)
    _require_int(cust, "avg_monthly_out", min_val=0)
    _require_str(cust, "home_geo")


def _validate_session_config(obj: dict[str, Any]) -> None:
    cfg = _require_dict(obj, "config")
    _require_ts(cfg, "night_start")
    _require_ts(cfg, "night_end")
    _require_int(cfg, "hold_capacity_per_hour", min_val=0)
    _require_int(cfg, "gap_timeout_ms", min_val=0)

    accounts = _require(cfg, "accounts")
    if not isinstance(accounts, list):
        raise InvalidFieldError("config.accounts")
    for acc in accounts:
        if not isinstance(acc, dict):
            raise InvalidFieldError("config.accounts")
        _require_str(acc, "account_id")
        _require_str(acc, "customer_id")
        _require_int(acc, "balance")

    _require_dict(cfg, "rules")


def parse_raw_json(raw_body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise MalformedJsonError() from exc
    if not isinstance(data, dict):
        raise MalformedJsonError()
    return data


def validate_event_structure(event: dict[str, Any]) -> datetime:
    """Validates envelope and type-specific fields. Returns parsed event ts."""
    _require_str(event, "session_id")
    _require_int(event, "seq", min_val=1)

    event_type = _require(event, "type")
    if not isinstance(event_type, str):
        raise InvalidFieldError("type")
    if event_type not in EVENT_TYPES:
        raise UnknownTypeError(event_type)

    ts = _require_ts(event, "ts")
    _require_ts(event, "received_at")

    if event_type == "SESSION_START":
        _validate_session_config(event)
    elif event_type == "SESSION_END":
        pass
    elif event_type == "RULES_UPDATE":
        _require_dict(event, "rules")
    elif event_type == "ANALYST_VERDICT":
        _require_int(event, "ref_seq", min_val=1)
        _require_enum(event, "verdict", VERDICTS)
    elif event_type == "BENEFICIARY_ADD":
        _validate_customer(event)
        ben = _require_dict(event, "beneficiary")
        _require_str(ben, "account_id")
        _require_str(ben, "bank")
        _require_str(ben, "name")
    elif event_type == "BILL_PAY":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_val=1)
        _require_str(event, "biller_category")
    elif event_type == "CARD_TXN":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_val=1)
        _require_str(event, "card_id")
        merchant = _require_dict(event, "merchant")
        _require_str(merchant, "id")
        _require_str(merchant, "category")
        _require_str(merchant, "country")
        _require_enum(event, "entry_mode", ENTRY_MODES)
    elif event_type == "DEVICE_CHANGE":
        _validate_customer(event)
        _require_str(event, "old_device_id")
        _require_str(event, "new_device_id")
    elif event_type == "LOGIN":
        _validate_customer(event)
        _require_str(event, "device_id")
        _require_str(event, "geo")
        _require_bool(event, "success")
    elif event_type == "MFS_CASHOUT":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_val=1)
        _require_str(event, "agent_id")
        _require_str(event, "geo")
        _validate_optional_memo(event)
    elif event_type == "PASSWORD_RESET":
        _validate_customer(event)
        _require_str(event, "device_id")
        _require_str(event, "method")
    elif event_type == "REMITTANCE_IN":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_val=1)
        _require_str(event, "source_country")
    elif event_type == "SALARY_CREDIT":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_val=1)
        _require_str(event, "source")
    elif event_type == "SIM_SWAP":
        _validate_customer(event)
    elif event_type == "TRANSFER":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_val=1)
        _require_enum(event, "rail", RAILS)
        _require_str(event, "device_id")
        _require_str(event, "geo")
        _validate_optional_memo(event)

        cp = _require_dict(event, "counterparty")
        _require_str(cp, "account_id")
        _require_str(cp, "bank")
        _require_str(cp, "name")
        if "first_seen" not in cp:
            raise MissingFieldError("counterparty.first_seen")
        first_seen = cp["first_seen"]
        if first_seen is not None:
            if not isinstance(first_seen, str) or not _DATE_RE.match(first_seen):
                raise InvalidFieldError("counterparty.first_seen")
            try:
                date.fromisoformat(first_seen)
            except ValueError as exc:
                raise InvalidFieldError("counterparty.first_seen") from exc

    return ts


def validate_session_and_accounts(event: dict[str, Any], session: SessionState | None) -> None:
    """Checks session existence and account membership before buffering."""
    if event["type"] == "SESSION_START":
        return

    if session is None:
        raise UnknownSessionError(event["session_id"])

    if event["type"] in MONEY_TYPES:
        if event["account_id"] not in session.accounts:
            raise UnknownAccountError(event["account_id"])
        if event["type"] == "TRANSFER" and event["rail"] == "INTERNAL":
            cp_acc = event["counterparty"]["account_id"]
            if cp_acc not in session.accounts:
                raise UnknownAccountError(cp_acc)