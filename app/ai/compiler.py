import hashlib
import time
from typing import Any

from app.ai.llm import translate_rules_batch
from app.core.config import settings
from app.core.constants import DECISIONS, OPERATORS, RULE_REASONS
from app.core.exceptions import CompilationFailedError
from app.modules.decide.engine import extract_required_facts
from app.store.models import CompiledRule, CompiledRuleset

_RULE_CACHE: dict[str, dict[str, Any]] = {}
_TOTAL_BUDGET_SECONDS = 6.5


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def _validate_condition(node: Any, depth: int = 0) -> None:
    if depth > 12 or not isinstance(node, dict):
        raise ValueError("Invalid condition node")

    if "all" in node:
        if len(node) != 1 or not isinstance(node["all"], list):
            raise ValueError("Invalid all node")
        for child in node["all"]:
            _validate_condition(child, depth + 1)
        return

    if "any" in node:
        if len(node) != 1 or not isinstance(node["any"], list):
            raise ValueError("Invalid any node")
        for child in node["any"]:
            _validate_condition(child, depth + 1)
        return

    if "not" in node:
        if len(node) != 1:
            raise ValueError("Invalid not node")
        _validate_condition(node["not"], depth + 1)
        return

    fact = node.get("fact")
    op = node.get("op")
    if not isinstance(fact, str) or not fact or op not in OPERATORS:
        raise ValueError(f"Invalid leaf node: {node}")

    if op in ("in", "not_in", "contains_any"):
        if not isinstance(node.get("value"), list):
            raise ValueError(f"Operator {op} requires list value")
    elif op != "is_missing" and "value" not in node:
        raise ValueError(f"Operator {op} requires value")


def _validate_compiled_payload(data: dict[str, Any]) -> dict[str, Any]:
    _validate_condition(data.get("when"))

    then = data.get("then")
    if not isinstance(then, dict):
        raise ValueError("Missing then block")

    decision = then.get("decision")
    reason = then.get("reason")
    freeze = then.get("freeze", False)
    stop = data.get("stop")

    if decision not in DECISIONS:
        raise ValueError(f"Invalid decision: {decision}")
    if reason not in RULE_REASONS:
        raise ValueError(f"Invalid reason: {reason}")
    if not isinstance(freeze, bool):
        raise ValueError("freeze must be bool")
    if not isinstance(stop, bool):
        raise ValueError("stop must be bool")

    return {
        "when": data["when"],
        "then": {
            "decision": decision,
            "reason": reason,
            "freeze": freeze if decision == "DECLINE" else False,
        },
        "stop": stop,
    }


async def compile_ruleset(raw_ruleset: dict[str, Any]) -> CompiledRuleset:
    enabled_raw = [r for r in raw_ruleset.get("rules", []) if r.get("enabled", True)]
    deadline = time.monotonic() + _TOTAL_BUDGET_SECONDS

    uncached = [r for r in enabled_raw if _text_hash(r["text"]) not in _RULE_CACHE]

    if uncached:
        pending = uncached
        for attempt in range(2):
            remaining = deadline - time.monotonic()
            if not pending or remaining <= 0.4:
                break
            batch_input = [{"id": r["id"], "text": r["text"]} for r in pending]
            try:
                raw_map = await translate_rules_batch(batch_input, deadline=deadline)
            except Exception as exc:
                print(f"[COMPILER ERROR] attempt {attempt + 1}: {exc}")
                continue

            next_pending = []
            for r in pending:
                raw_ast = raw_map.get(r["id"])
                try:
                    if not isinstance(raw_ast, dict):
                        raise ValueError(f"Missing rule id {r['id']}")
                    _RULE_CACHE[_text_hash(r["text"])] = _validate_compiled_payload(raw_ast)
                except Exception as exc:
                    print(f"[AST VALIDATION ERROR] {r['id']}: {exc}")
                    next_pending.append(r)
            pending = next_pending

        if pending:
            raise CompilationFailedError(", ".join(r["id"] for r in pending))

    compiled_rules: list[CompiledRule] = []
    for r in enabled_raw:
        spec = _RULE_CACHE[_text_hash(r["text"])]
        compiled_rules.append(
            CompiledRule(
                id=r["id"],
                priority=r["priority"],
                enabled=True,
                when=spec["when"],
                decision=spec["then"]["decision"],
                reason=spec["then"]["reason"],
                freeze=spec["then"]["freeze"],
                stop=spec["stop"],
            )
        )

    default = raw_ruleset["default"]
    return CompiledRuleset(
        version=raw_ruleset["version"],
        default_decision=default["decision"],
        default_reason=default["reason"],
        rules=compiled_rules,
        required_facts=extract_required_facts(compiled_rules),
    )