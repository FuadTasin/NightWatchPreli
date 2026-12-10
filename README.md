# Night Watch — Real-Time Banking Fraud Rule Engine

**Byte City AI Hackathon | RUET CSE Fest 2K27 (Mission 01 — Preliminary)**

Night Watch is a real-time, asynchronous fraud detection and ledger enforcement API built for Byte City Bank. It ingests high-concurrency, messy event streams across isolated simulated banking nights (`session_id`), dynamically compiles spoken-English fraud rules into deterministic Abstract Syntax Trees (ASTs) mid-night, computes 49 temporal sliding-window features and 8 built-in facts, and enforces exact account balances, holds, freezes, and analyst verdicts.

---

## Tech Stack

- **Framework:** FastAPI (`>=0.115.0`) + Uvicorn (`--workers 1`)
- **Async HTTP & Concurrency:** `httpx.AsyncClient` (connection pooling) & `asyncio.Condition` (non-blocking per-session stream sequencing)
- **AI Rule Compiler:** OpenAI-compatible LLM integration (Groq `openai/gpt-oss-120b` primary with automatic multi-model & multi-provider failover to `openai/gpt-oss-20b`, `llama-3.3-70b-versatile`, and Gemini Flash)
- **Package Management:** `uv` (`pyproject.toml`, `uv.lock`, and exported `requirements.txt`)
- **Language:** Python 3.12+

---

## Folder Structure

```text
NightWatchPreli/
├── app/
│   ├── main.py                  # FastAPI entrypoint exposing GET /health and POST /decide
│   ├── ai/
│   │   ├── compiler.py          # Batched rule compiler, SHA-256 rule caching & AST validator
│   │   ├── llm.py               # Async HTTP client with deadline-bounded multi-model failover
│   │   └── prompts.py           # Compact system prompt encoding Rule Language §1.1–§2
│   ├── core/
│   │   ├── config.py            # Environment loader with quote-stripping & fallback settings
│   │   ├── constants.py         # Enums, operators, reason codes & graded keyword sets
│   │   └── exceptions.py        # Domain error classes mapped to HTTP 400, 409, and 422
│   ├── modules/
│   │   ├── decide/
│   │   │   ├── router.py        # /decide request lifecycle, validation & sequencer handoff
│   │   │   ├── validator.py     # Pre-buffer schema, type, timestamp & account validation
│   │   │   ├── sequencer.py     # Per-session asyncio.Condition buffer, gap timer & idempotency
│   │   │   ├── engine.py        # Deterministic AST evaluator, strict JSON typing & NFC matching
│   │   │   ├── features.py      # 8 built-in facts + 49 sliding-window & time-since features
│   │   │   └── pipeline.py      # 7-step banking decision pipeline, ledger, holds & freezes
│   │   └── health/
│   │       └── router.py        # GET /health readiness endpoint
│   └── store/
│       ├── memory.py            # Isolated per-session state registry
│       └── models.py            # SessionState, AccountState, CompiledRule & history models
├── scripts/
│   ├── replay_night0.py         # Companion Night 0 (P-03) end-to-end verification script
│   └── test_stress.py           # 9-dimension concurrency, OOO, ledger & edge-case stress suite
├── .env.example                 # Environment variable template
├── pyproject.toml               # Project metadata & dependencies
├── requirements.txt             # Production dependency export for cloud hosts
└── uv.lock                      # Locked dependency tree
```

---

## How Night Watch Solves the Problem

### 1. Pre-Buffer Strict Validation (`validator.py`)

Every incoming `POST /decide` payload is validated **before** touching session state or sequence buffers:

- Catches `MALFORMED_JSON`, `MISSING_FIELD`, `INVALID_FIELD`, `UNKNOWN_TYPE`, `UNKNOWN_SESSION`, and `UNKNOWN_ACCOUNT` (`HTTP 400`).
- Invalid requests never consume a `seq` slot or alter balances, allowing the stream to recover cleanly when a valid event for that `seq` arrives.

### 2. Non-Blocking Out-of-Order Sequencer & Idempotency (`sequencer.py`)

Mobile network congestion causes events to arrive out of order, duplicated, or dropped:

- **Per-Session `asyncio.Condition`:** Each `session_id` has an isolated condition lock that releases while waiting, ensuring multiple simulated nights run concurrently without blocking one another.
- **Gap Timeout (`gap_timeout_ms`):** When a higher `seq` arrives early, the lowest buffered `seq` owns a deadline timer (`1500 ms`). If the missing `seq` does not arrive in time, the engine skips the dropped slot and advances cleanly.
- **Exact Idempotency & Conflict Detection:** Duplicate deliveries (`seq <= last_processed_seq`) return the exact cached HTTP status and JSON body (even across mid-night rule updates), raise `409 PAYLOAD_MISMATCH` if the payload differs, or raise `409 STALE_SEQ` if a dropped slot arrives late.

### 3. Batched & Cached Natural-Language Rule Compiler (`compiler.py`, `llm.py`, `prompts.py`)

- **Single-Batch Translation:** On `SESSION_START` and `RULES_UPDATE`, uncached enabled rules are compiled together in a single structured JSON call, avoiding redundant system-prompt tokens.
- **SHA-256 Caching:** Identical rule texts across updates or sessions resolve in `0 ms` from an in-memory SHA-256 cache.
- **Deadline-Bounded Failover:** All retry/failover candidates share a strict sub-8-second budget (`6.5 s` ceiling), rotating automatically across independent model quotas (`openai/gpt-oss-120b` → `openai/gpt-oss-20b` → `llama-3.3-70b-versatile` → optional Gemini fallback).
- **Unknown Concept Safety:** Unrecognized concepts or undefined time windows compile to `unknown.<name>`, evaluating safely as missing (`false`, or `true` under `not` / `is_missing`) rather than hallucinating approximations.

### 4. Exact 49-Feature & 8-Fact Engine (`features.py`, `engine.py`)

- Computes all 8 built-in facts (`account.balance`, `txn.hour` in `Asia/Dhaka`, `txn.geo_is_home`, `txn.amount_pct_of_monthly_avg`, `counterparty.*`) and all 49 `f.*` Keyword Table features over `[t - W, t]` windows and `floor((t - t_prev) / 60)` intervals.
- Evaluates rules sorted by `(priority, id)` with strict JSON type checking (`bool` is never coerced to `int`), Unicode NFC case-insensitive `contains_any`, `stop` short-circuiting, and severity resolution (`DECLINE > HOLD > APPROVE`).
- Exports **only** the graded facts referenced by currently enabled rules in `facts`.

### 5. Deterministic 7-Step Banking Pipeline (`pipeline.py`)

1. **Money In (`SALARY_CREDIT`, `REMITTANCE_IN`):** Immediately approves and credits `account_id`, even if frozen.
2. **Account Freeze Check:** Declines outgoing payments with `ACCOUNT_FROZEN` if frozen.
3. **Available Balance Check:** Declines outgoing payments with `INSUFFICIENT_FUNDS` if `balance < amount`.
4. **Live Rule Evaluation:** Runs compiled rules against current facts and historical features.
5. **Hourly Hold Capacity:** Tracks holds per Dhaka clock hour (`hold_capacity_per_hour`); downgrades excess holds to `APPROVE` with `HOLD_CAPACITY_EXCEEDED` without replenishing capacity upon analyst resolution.
6. **Account Freeze Action:** Freezes the source account permanently for the night when any matched `DECLINE` rule specifies `freeze: true`.
7. **Atomic Ledger Commit:** Applies debits, hold reservations, and `INTERNAL` counterparty credits (immediately on `APPROVE`, or upon `ANALYST_VERDICT: LEGIT` for `HOLD`), and marks `counterparty.confirmed_fraud` on `FRAUD` verdicts.

---

## Local Setup & Verification

```bash
# 1. Copy environment template and add your API key(s)
cp .env.example .env

# 2. Install dependencies with uv
uv sync

# 3. Run Night 0 replay verification
uv run python scripts/replay_night0.py

# 4. Run full concurrency, OOO, ledger & edge-case stress suite
uv run python scripts/test_stress.py

# 5. Start the server locally
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

---

## Production Deployment Notes

- **Single Worker Requirement:** Always run with `--workers 1` (`uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`) so per-session in-memory ledgers and sequence buffers remain consistent across concurrent requests.
- **Endpoints:**
  - `GET /health` → `200 {"status": "ok"}`
  - `POST /decide` → Synchronous event processing (`200`, `400`, `409`, or `422`)