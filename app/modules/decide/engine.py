import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.constants import GRADED_FACT_KEYWORDS
from app.modules.decide.features import compute_fact, compute_facts
from app.store.models import CompiledRule, CompiledRuleset, SessionState

_DECISION_RANK = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}

EVENT_FIELD_KEYWORDS = frozenset({
    "event.type",
    "event.amount",
    "event.account_id",
    "event.customer.id",
    "event.customer.segment",
    "event.customer.age_band",
    "event.customer.account_age_days",
    "event.customer.last_active_days",
    "event.customer.avg_monthly_out",
    "event.customer.home_geo",
    "event.geo",
    "event.device_id",
    "event.rail",
    "event.memo",
    "event.counterparty.account_id",
    "event.counterparty.bank",
    "event.counterparty.name",
    "event.counterparty.first_seen",
    "event.agent_id",
    "event.card_id",
    "event.merchant.id",
    "event.merchant.category",
    "event.merchant.country",
    "event.entry_mode",
    "event.biller_category",
    "event.source",
    "event.source_country",
    "event.success",
    "event.old_device_id",
    "event.new_device_id",
    "event.method",
    "event.beneficiary.account_id",
    "event.beneficiary.bank",
    "event.beneficiary.name",
    "event.ref_seq",
    "event.verdict",
})


@dataclass
class EngineResult:
    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    should_freeze: bool
    facts: dict[str, Any]


def _json_type(val: Any) -> str | None:
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, int):
        return "int"
    if isinstance(val, str):
        return "str"
    return None


def _strict_eq(a: Any, b: Any) -> bool:
    ta, tb = _json_type(a), _json_type(b)
    return ta is not None and ta == tb and a == b


def _normalize_text(text: str) -> str:
    return unicodedata.normalize("NFC", text).lower()


def _walk_graded_facts(node: dict[str, Any], out: list[str], seen: set[str]) -> None:
    if "fact" in node:
        name = node["fact"]
        if isinstance(name, str) and name in GRADED_FACT_KEYWORDS and name not in seen:
            seen.add(name)
            out.append(name)
    elif "all" in node:
        for child in node["all"]:
            _walk_graded_facts(child, out, seen)
    elif "any" in node:
        for child in node["any"]:
            _walk_graded_facts(child, out, seen)
    elif "not" in node:
        _walk_graded_facts(node["not"], out, seen)


def extract_required_facts(rules: list[CompiledRule]) -> list[str]:
    """Collects graded built-in and f.* fact names read by enabled rules."""
    ordered = sorted((r for r in rules if r.enabled), key=lambda r: (r.priority, r.id))
    result: list[str] = []
    seen: set[str] = set()
    for rule in ordered:
        _walk_graded_facts(rule.when, result, seen)
    return result


def _eval_leaf(fact_val: Any, op: str, target: Any) -> bool:
    if op == "is_missing":
        return fact_val is None

    if fact_val is None:
        return False

    ft = _json_type(fact_val)
    if ft is None:
        return False

    if op == "eq":
        return ft == _json_type(target) and fact_val == target

    if op == "neq":
        return ft == _json_type(target) and fact_val != target

    if op in ("gt", "gte", "lt", "lte"):
        if ft != "int" or _json_type(target) != "int":
            return False
        if op == "gt":
            return fact_val > target
        if op == "gte":
            return fact_val >= target
        if op == "lt":
            return fact_val < target
        return fact_val <= target

    if op == "in":
        if not isinstance(target, list):
            return False
        return any(_strict_eq(fact_val, item) for item in target)

    if op == "not_in":
        if not isinstance(target, list):
            return False
        return not any(_strict_eq(fact_val, item) for item in target)

    if op == "contains_any":
        if ft != "str" or not isinstance(target, list):
            return False
        haystack = _normalize_text(fact_val)
        return any(
            isinstance(needle, str) and _normalize_text(needle) in haystack
            for needle in target
        )

    return False


def _eval_condition(
    node: dict[str, Any],
    session: SessionState,
    event: dict[str, Any],
    ts: datetime,
    facts_cache: dict[str, Any],
) -> bool:
    if "all" in node:
        return all(_eval_condition(c, session, event, ts, facts_cache) for c in node["all"])
    if "any" in node:
        return any(_eval_condition(c, session, event, ts, facts_cache) for c in node["any"])
    if "not" in node:
        return not _eval_condition(node["not"], session, event, ts, facts_cache)

    name = node["fact"]
    if name in facts_cache:
        val = facts_cache[name]
    elif name in EVENT_FIELD_KEYWORDS:
        val = compute_fact(session, event, ts, name)
    else:
        val = None

    return _eval_leaf(val, node["op"], node.get("value"))


def evaluate_ruleset(
    ruleset: CompiledRuleset,
    session: SessionState,
    event: dict[str, Any],
    ts: datetime,
) -> EngineResult:
    facts = compute_facts(session, event, ts, ruleset.required_facts)
    enabled_rules = sorted(
        (r for r in ruleset.rules if r.enabled),
        key=lambda r: (r.priority, r.id),
    )

    matched: list[CompiledRule] = []
    for rule in enabled_rules:
        if _eval_condition(rule.when, session, event, ts, facts):
            matched.append(rule)
            if rule.stop:
                break

    if not matched:
        return EngineResult(
            decision=ruleset.default_decision,
            reason_codes=[ruleset.default_reason],
            matched_rules=[],
            should_freeze=False,
            facts=facts,
        )

    decision = max(matched, key=lambda r: _DECISION_RANK[r.decision]).decision
    matched_ids = [r.id for r in matched]
    should_freeze = decision == "DECLINE" and any(
        r.decision == "DECLINE" and r.freeze for r in matched
    )

    reasons: list[str] = []
    for r in matched:
        if r.reason != "NONE" and r.reason not in reasons:
            reasons.append(r.reason)
    if not reasons:
        reasons = ["NONE"]

    return EngineResult(
        decision=decision,
        reason_codes=reasons,
        matched_rules=matched_ids,
        should_freeze=should_freeze,
        facts=facts,
    )