import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class AccountState:
    account_id: str
    customer_id: str
    balance: int
    frozen: bool = False


@dataclass
class HoldRecord:
    seq: int
    account_id: str
    amount: int
    rail: str | None = None
    counterparty_account_id: str | None = None
    resolved: bool = False


@dataclass
class CompiledRule:
    id: str
    priority: int
    enabled: bool
    when: dict[str, Any]
    decision: str
    reason: str
    freeze: bool
    stop: bool


@dataclass
class CompiledRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list[CompiledRule] = field(default_factory=list)
    required_facts: list[str] = field(default_factory=list)


@dataclass
class CachedResponse:
    payload_canonical: str
    status_code: int
    body: dict[str, Any]


@dataclass
class HistoryEntry:
    seq: int
    ts: datetime
    event: dict[str, Any]


@dataclass
class SessionState:
    session_id: str
    night_start: datetime
    night_end: datetime
    hold_capacity_per_hour: int
    gap_timeout_ms: int
    accounts: dict[str, AccountState]
    ruleset: CompiledRuleset

    # Sequencing & concurrency (Condition releases its lock during await)
    condition: asyncio.Condition = field(default_factory=asyncio.Condition)
    next_expected_seq: int = 2
    in_flight_seq: int | None = None
    processed: dict[int, CachedResponse] = field(default_factory=dict)
    skipped_seqs: set[int] = field(default_factory=set)
    waiting_counts: dict[int, int] = field(default_factory=dict)

    # Bank state & event history
    history: list[HistoryEntry] = field(default_factory=list)
    history_by_seq: dict[int, HistoryEntry] = field(default_factory=dict)
    holds: dict[int, HoldRecord] = field(default_factory=dict)
    holds_per_hour: dict[str, int] = field(default_factory=dict)
    confirmed_fraud_payees: set[str] = field(default_factory=set)