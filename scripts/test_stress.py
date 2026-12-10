
import asyncio
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import app

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else None

# Unique ID for every test run
RUN = str(int(time.time() * 1000))

GAP_MS = 8000 if BASE_URL else 300

CUST = {
    "id": "C-1",
    "segment": "SALARIED",
    "age_band": "26-35",
    "avg_monthly_out": 20000,
    "home_geo": "Dhaka",
    "account_age_days": 500,
    "last_active_days": 1,
}


def make_start(
    sid: str,
    balance: int,
    hold_cap: int,
    rules: list[dict],
    accounts=None,
) -> dict:
    return {
        "session_id": sid,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_cap,
            "gap_timeout_ms": GAP_MS,
            "accounts": accounts
            or [
                {
                    "account_id": "A-1",
                    "customer_id": "C-1",
                    "balance": balance,
                },
                {
                    "account_id": "A-2",
                    "customer_id": "C-2",
                    "balance": 1000,
                },
            ],
            "rules": {
                "version": "R-1",
                "default": {
                    "decision": "APPROVE",
                    "reason": "NONE",
                },
                "rules": rules,
            },
        },
    }


def make_transfer(
    sid: str,
    seq: int,
    sec: int,
    amount: int,
    rail: str = "NPSB",
    cp_id: str = "X-9",
    first_seen=None,
    memo: str | None = None,
) -> dict:
    mm, ss = divmod(sec, 60)

    ts = f"2026-12-10T22:{mm:02d}:{ss:02d}+06:00"

    ev = {
        "session_id": sid,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": ts,
        "customer": CUST,
        "account_id": "A-1",
        "amount": amount,
        "rail": rail,
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": cp_id,
            "bank": (
                "Byte City Bank"
                if rail == "INTERNAL"
                else "Other Bank"
            ),
            "name": "Test Payee",
            "first_seen": first_seen,
        },
    }

    if memo is not None:
        ev["memo"] = memo

    return ev


async def main() -> None:
    client_kwargs = (
        {
            "base_url": BASE_URL,
            "timeout": 30.0,
        }
        if BASE_URL
        else {
            "transport": httpx.ASGITransport(app=app),
            "base_url": "http://test",
            "timeout": 30.0,
        }
    )

    rush, ooo, mech, tricky = (
        f"S-{name}-{RUN}"
        for name in ("RUSH", "OOO", "MECH", "TRICKY")
    )

    async with httpx.AsyncClient(**client_kwargs) as c:

        # =====================================================
        # 1. VALIDATION ERRORS
        # =====================================================

        r = await c.post(
            "/decide",
            content=b"{bad json",
            headers={"Content-Type": "application/json"},
        )

        assert (
            r.status_code == 400
            and r.json() == {"error": "MALFORMED_JSON"}
        ), f"Unexpected response: {r.status_code} {r.text}"

        r = await c.post(
            "/decide",
            json={
                "session_id": "S-NONE",
                "seq": 2,
                "type": "SESSION_END",
                "ts": "2026-12-10T22:01:00+06:00",
                "received_at": "2026-12-10T22:01:00+06:00",
            },
        )

        assert (
            r.status_code == 400
            and r.json() == {"error": "UNKNOWN_SESSION"}
        ), f"Unexpected response: {r.status_code} {r.text}"

        r = await c.post(
            "/decide",
            json={
                "session_id": "S-VAL",
                "seq": 1,
                "type": "BOGUS",
                "ts": "2026-12-10T22:01:00+06:00",
                "received_at": "2026-12-10T22:01:00+06:00",
            },
        )

        assert (
            r.status_code == 400
            and r.json() == {"error": "UNKNOWN_TYPE"}
        ), f"Unexpected response: {r.status_code} {r.text}"

        print(
            "[PASS] 1. Validation errors "
            "(MALFORMED_JSON, UNKNOWN_SESSION, UNKNOWN_TYPE)"
        )

        # =====================================================
        # 2. RUSH-HOUR CONCURRENCY
        # =====================================================

        r = await c.post(
            "/decide",
            json=make_start(
                rush,
                balance=10000,
                hold_cap=5,
                rules=[],
            ),
        )

        assert r.status_code == 200, r.text

        tasks = [
            c.post(
                "/decide",
                json=make_transfer(
                    rush,
                    seq=i + 2,
                    sec=i + 1,
                    amount=1000,
                ),
            )
            for i in range(30)
        ]

        resps = await asyncio.gather(*tasks)

        decisions = []

        for x in resps:
            body = x.json()

            assert "decision" in body, (
                f"status={x.status_code} body={x.text}"
            )

            decisions.append(body["decision"])

        reasons = [
            x.json()["reason_codes"]
            for x in resps
        ]

        assert decisions.count("APPROVE") == 10, (
            f"Expected 10 approvals, "
            f"got {decisions.count('APPROVE')}"
        )

        assert reasons.count(["INSUFFICIENT_FUNDS"]) == 20

        assert resps[-1].json()["balance_after"] == 0

        print(
            "[PASS] 2. Rush-hour concurrency "
            "(30 parallel debits -> exact balance 0)"
        )

        # =====================================================
        # 3. OUT-OF-ORDER, DUPLICATE, PAYLOAD MISMATCH
        # =====================================================

        r = await c.post(
            "/decide",
            json=make_start(
                ooo,
                balance=50000,
                hold_cap=5,
                rules=[],
            ),
        )

        assert r.status_code == 200, r.text

        # seq=2 is dropped. Send seq=3.
        ev3 = make_transfer(
            ooo,
            seq=3,
            sec=20,
            amount=1000,
        )

        r3 = await c.post("/decide", json=ev3)

        assert (
            r3.status_code == 200
            and r3.json()["balance_after"] == 49000
        ), f"Unexpected response: {r3.status_code} {r3.text}"

        # Duplicate seq=3 -> exact cached response
        r3_dup = await c.post("/decide", json=ev3)

        assert (
            r3_dup.status_code == 200
            and r3_dup.json() == r3.json()
        )

        # Same seq with different payload
        ev3_bad = dict(ev3, amount=2000)

        r3_mis = await c.post("/decide", json=ev3_bad)

        assert (
            r3_mis.status_code == 409
            and r3_mis.json() == {"error": "PAYLOAD_MISMATCH"}
        )

        # Late seq=2
        r2_late = await c.post(
            "/decide",
            json=make_transfer(
                ooo,
                seq=2,
                sec=10,
                amount=500,
            ),
        )

        assert (
            r2_late.status_code == 409
            and r2_late.json() == {"error": "STALE_SEQ"}
        )

        print(
            "[PASS] 3. OOO drop, duplicate idempotency, "
            "PAYLOAD_MISMATCH, STALE_SEQ"
        )

        # =====================================================
        # 4. HOLD CAPACITY, ANALYST VERDICT, FREEZE, MONEY-IN
        # =====================================================

        rules_mechanics = [
            {
                "id": "R-HOLD-MEMO",
                "priority": 10,
                "enabled": True,
                "text": (
                    'If the memo contains any of these, ignoring case: '
                    '"urgent", "lottery", hold it for the analysts as a '
                    "social engineering scam, and don't check any further rules."
                ),
            },
            {
                "id": "R-CONFIRMED",
                "priority": 5,
                "enabled": True,
                "text": (
                    "If the bank's analysts have confirmed this payee as a "
                    "fraudster, decline it as a social engineering scam, "
                    "freeze the account, and don't check any further rules."
                ),
            },
        ]

        r = await c.post(
            "/decide",
            json=make_start(
                mech,
                balance=50000,
                hold_cap=1,
                rules=rules_mechanics,
            ),
        )

        assert r.status_code == 200, r.text

        # seq 2: INTERNAL transfer with URGENT -> HOLD
        r2 = await c.post(
            "/decide",
            json=make_transfer(
                mech,
                2,
                10,
                5000,
                rail="INTERNAL",
                cp_id="A-2",
                memo="URGENT help",
            ),
        )

        assert (
            r2.status_code == 200
            and r2.json()["decision"] == "HOLD"
            and r2.json()["balance_after"] == 45000
        ), f"Unexpected response: {r2.status_code} {r2.text}"

        # seq 3: Second hold -> APPROVE due to capacity
        r3 = await c.post(
            "/decide",
            json=make_transfer(
                mech,
                3,
                20,
                3000,
                cp_id="X-SCAM",
                memo="lottery win",
            ),
        )

        assert (
            r3.status_code == 200
            and r3.json()["decision"] == "APPROVE"
        ), f"Unexpected response: {r3.status_code} {r3.text}"

        assert r3.json()["reason_codes"] == [
            "HOLD_CAPACITY_EXCEEDED"
        ]

        assert r3.json()["matched_rules"] == ["R-HOLD-MEMO"]

        # seq 4: Analyst verdict LEGIT -> credits A-2
        r4 = await c.post(
            "/decide",
            json={
                "session_id": mech,
                "seq": 4,
                "type": "ANALYST_VERDICT",
                "ts": "2026-12-10T22:00:30+06:00",
                "received_at": "2026-12-10T22:00:30+06:00",
                "ref_seq": 2,
                "verdict": "LEGIT",
            },
        )

        assert (
            r4.status_code == 200
            and r4.json()["decision"] == "ACK"
        ), f"Unexpected response: {r4.status_code} {r4.text}"

        # seq 5: Analyst verdict FRAUD on seq 3
        r5 = await c.post(
            "/decide",
            json={
                "session_id": mech,
                "seq": 5,
                "type": "ANALYST_VERDICT",
                "ts": "2026-12-10T22:00:40+06:00",
                "received_at": "2026-12-10T22:00:40+06:00",
                "ref_seq": 3,
                "verdict": "FRAUD",
            },
        )

        assert r5.status_code == 200, r5.text

        # seq 6: Transfer to confirmed-fraud payee -> DECLINE + FREEZE
        r6 = await c.post(
            "/decide",
            json=make_transfer(
                mech,
                6,
                50,
                1000,
                cp_id="X-SCAM",
            ),
        )

        b6 = r6.json()

        assert b6["decision"] == "DECLINE", b6
        assert b6["actions"] == [
            {"type": "FREEZE", "account_id": "A-1"}
        ], b6

        assert b6["facts"]["counterparty.confirmed_fraud"] is True

        # seq 7: SALARY_CREDIT into frozen A-1 -> still approved
        r7 = await c.post(
            "/decide",
            json={
                "session_id": mech,
                "seq": 7,
                "type": "SALARY_CREDIT",
                "ts": "2026-12-10T22:01:00+06:00",
                "received_at": "2026-12-10T22:01:00+06:00",
                "customer": CUST,
                "account_id": "A-1",
                "amount": 8000,
                "source": "RUET",
            },
        )

        assert (
            r7.status_code == 200
            and r7.json()["decision"] == "APPROVE"
            and r7.json()["balance_after"] == 50000
        ), f"Unexpected response: {r7.status_code} {r7.text}"

        # seq 8: Outgoing transfer from frozen account -> DECLINE
        r8 = await c.post(
            "/decide",
            json=make_transfer(
                mech,
                8,
                70,
                500,
            ),
        )

        assert (
            r8.status_code == 200
            and r8.json()["reason_codes"] == ["ACCOUNT_FROZEN"]
        ), f"Unexpected response: {r8.status_code} {r8.text}"

        print(
            "[PASS] 4. Hold capacity, analyst verdicts, "
            "confirmed_fraud, freeze, money-in on frozen"
        )

        # =====================================================
        # 5. UNKNOWN FACT + STRICT TYPE MISMATCH
        # =====================================================

        rules_tricky = [
            {
                "id": "R-UNKNOWN",
                "priority": 10,
                "enabled": True,
                "text": (
                    "If the customer's credit risk score is 80 or more, "
                    "decline it as mule activity, and don't check any "
                    "further rules."
                ),
            },
            {
                "id": "R-TYPE",
                "priority": 20,
                "enabled": True,
                "text": (
                    "If counterparty.is_new equals the number 1, "
                    "hold it for the analysts as an account takeover, "
                    "and keep checking the rest."
                ),
            },
        ]

        r = await c.post(
            "/decide",
            json=make_start(
                tricky,
                balance=50000,
                hold_cap=5,
                rules=rules_tricky,
            ),
        )

        assert r.status_code == 200, r.text

        r2 = await c.post(
            "/decide",
            json=make_transfer(
                tricky,
                2,
                10,
                1000,
            ),
        )

        assert r2.status_code == 200, r2.text

        b2 = r2.json()

        assert (
            b2["decision"] == "APPROVE"
            and b2["matched_rules"] == []
        ), f"Unexpected match: {b2}"

        assert b2["facts"] == {
            "counterparty.is_new": True
        }, f"Unexpected facts: {b2['facts']}"

        print(
            "[PASS] 5. Unknown fact + strict JSON type mismatch "
            "+ exact facts filtering"
        )

    print("\nALL STRESS & EDGE-CASE TESTS PASSED!")


if __name__ == "__main__":
    asyncio.run(main())
