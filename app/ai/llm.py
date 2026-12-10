import json
import re
import time
from typing import Any

import httpx

from app.ai.prompts import SYSTEM_PROMPT
from app.core.config import settings

_CODE_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)
_client: httpx.AsyncClient | None = None

_GROQ_MODEL_POOL = (
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "llama-3.3-70b-versatile",
)


def _get_client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(
            limits=httpx.Limits(max_connections=50, max_keepalive_connections=20)
        )
    return _client


def _extract_json(content: str) -> dict[str, Any]:
    cleaned = _CODE_FENCE_RE.sub("", content.strip())
    try:
        data = json.loads(cleaned)
    except ValueError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"No JSON object in LLM response: {cleaned[:120]}")
        data = json.loads(cleaned[start : end + 1])

    if not isinstance(data, dict):
        raise ValueError("LLM response JSON is not an object")
    return data


async def _call_openai_compat(
    base_url: str,
    api_key: str,
    model: str,
    user_content: str,
    timeout: float,
) -> dict[str, Any]:
    url = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
    }

    if "groq.com" in base_url and "gpt-oss" in model:
        payload["reasoning_effort"] = "low"
        payload["reasoning_format"] = "hidden"

    client = _get_client()
    resp = await client.post(url, headers=headers, json=payload, timeout=timeout)
    if resp.status_code >= 400:
        raise RuntimeError(f"[{model}] HTTP {resp.status_code}: {resp.text[:250]}")

    body = resp.json()
    content = body["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not content.strip():
        raise ValueError(f"[{model}] Empty LLM content")
    return _extract_json(content)


def _provider_candidates() -> list[tuple[str, str, str]]:
    candidates: list[tuple[str, str, str]] = [
        (settings.llm_base_url, settings.llm_api_key, settings.llm_model)
    ]
    if "groq.com" in settings.llm_base_url:
        for alt in _GROQ_MODEL_POOL:
            if alt != settings.llm_model:
                candidates.append((settings.llm_base_url, settings.llm_api_key, alt))
    if (
        settings.fallback_llm_base_url
        and settings.fallback_llm_api_key
        and settings.fallback_llm_model
    ):
        candidates.append(
            (
                settings.fallback_llm_base_url,
                settings.fallback_llm_api_key,
                settings.fallback_llm_model,
            )
        )
    return candidates


async def translate_rules_batch(
    rules: list[dict[str, str]], deadline: float
) -> dict[str, dict[str, Any]]:
    if not settings.llm_api_key or not settings.llm_model:
        raise RuntimeError("LLM_API_KEY and LLM_MODEL must be set")

    user_content = json.dumps(rules, ensure_ascii=False)
    last_err: Exception | None = None

    for base_url, api_key, model in _provider_candidates():
        remaining = deadline - time.monotonic()
        if remaining <= 0.4:
            break
        per_call_timeout = min(settings.llm_timeout_seconds, 3.2, remaining)
        try:
            data = await _call_openai_compat(
                base_url, api_key, model, user_content, per_call_timeout
            )
            compiled_map = data.get("rules")
            if isinstance(compiled_map, dict):
                return compiled_map
            if len(rules) == 1 and "when" in data and "then" in data:
                return {rules[0]["id"]: data}
            raise ValueError(f"[{model}] Missing 'rules' object in response")
        except Exception as exc:
            last_err = exc
            print(f"[LLM FAILOVER] {type(exc).__name__}: {exc}")

    raise RuntimeError(f"All LLM candidates failed: {last_err}")