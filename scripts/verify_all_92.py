import asyncio
import time
import httpx

BASE_URL = "https://nightwatchpreli.onrender.com"


async def post_event(client: httpx.AsyncClient, payload: str | dict):
    t0 = time.perf_counter()
    if isinstance(payload, str):
        resp = await client.post(
            f"{BASE_URL}/decide",
            content=payload.encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
    else:
        resp = await client.post(f"{BASE_URL}/decide", json=payload)
    elapsed_ms = (time.perf_counter() - t0) * 1000
    return resp, elapsed_ms


def base_customer(cid="C-1", home_geo="Dhaka", avg_out=20000):
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 500,
        "last_active_days": 1,
        "avg_monthly_out": avg_out,
        "home_geo": home_geo,
    }


def session_start(
    sid: str,
    rules: list[dict],
    balance: int = 100000,
    hold_cap: int = 5,
    gap_ms: int = 1500,
    ts: str = "2026-12-10T22:00:00+06:00",
    seq: int = 1,
):
    return {
        "session_id": sid,
        "seq": seq,
        "type": "SESSION_START",
        "ts": ts,
        "received_at": ts,
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_cap,
            "gap_timeout_ms": gap_ms,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": balance},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 25000},
            ],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": rules,
            },
        },
    }


async def run_checks():
    async with httpx.AsyncClient(timeout=15.0) as client:
        # 1. Health & latency
        t0 = time.perf_counter()
        r = await client.get(f"{BASE_URL}/health")
        ms = (time.perf_counter() - t0) * 1000
        assert r.status_code == 200 and r.json() == {"status": "ok"}, f"Health failed: {r.text}"
        print(f"[PASS] 1-2, 76-77, 82: /health OK ({ms:.1f} ms)")

        # 2. Validation & sequence semantics (400 / 409)
        r, _ = await post_event(client, "{bad json")
        assert r.status_code == 400 and r.json().get("error") == "MALFORMED_JSON"

        r, _ = await post_event(client, {
            "session_id": "NO-SUCH-SESSION",
            "seq": 1,
            "type": "LOGIN",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "customer": base_customer(),
            "device_id": "D-1",
            "geo": "Dhaka",
            "success": True,
        })
        assert r.status_code == 400 and r.json().get("error") == "UNKNOWN_SESSION"

        s = "S-VERIFY-1"
        r, _ = await post_event(client, session_start(s, rules=[]))
        assert r.status_code == 200 and r.json()["decision"] == "ACK"

        # Non-seq-1 SESSION_START
        r, _ = await post_event(client, session_start(s, rules=[], seq=2))
        assert r.status_code in (400, 409), (
            f"Unexpected status for seq=2 SESSION_START: {r.status_code}: {r.text}"
        )

        # Unknown type
        r, _ = await post_event(client, {
            "session_id": s,
            "seq": 2,
            "type": "BOGUS_TYPE",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
        })
        assert r.status_code == 400 and r.json().get("error") == "UNKNOWN_TYPE"

        # Missing field
        r, _ = await post_event(client, {
            "session_id": s,
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "customer": base_customer(),
            "account_id": "A-1",
            "amount": 5000,
        })
        assert r.status_code == 400 and r.json().get("error") == "MISSING_FIELD"

        # Unknown account
        r, _ = await post_event(client, {
            "session_id": s,
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:00+06:00",
            "customer": base_customer(),
            "account_id": "A-999",
            "amount": 5000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "BRAC", "name": "Payee", "first_seen": None},
        })
        assert r.status_code == 400 and r.json().get("error") == "UNKNOWN_ACCOUNT"
        print("[PASS] 3-7, 56, 67-70, 75: Validation & error codes")

        # 3. Rule compilation, Bangla memo, priority, stop, freeze, verdict, money-in
        s2 = "S-VERIFY-2"
        rules = [
            {
                "id": "R-FREEZE-BANGLA",
                "priority": 10,
                "enabled": True,
                "text": 'If the transfer memo contains any of these, ignoring case: "জরুরি", and the amount is 30000 Taka or more, then decline it as mule activity and freeze the account, and don\'t check any further rules.',
            },
            {
                "id": "R-DISABLED",
                "priority": 5,
                "enabled": False,
                "text": "If the amount is 1 Taka or more, then decline it as card testing, and don't check any further rules.",
            },
        ]
        r, ms = await post_event(client, session_start(s2, rules=rules, balance=80000))
        assert r.status_code == 200 and ms < 8000, f"Rule compile failed ({ms:.0f}ms): {r.text}"

        # Seq 2: Transfer with Bangla memo -> triggers DECLINE + FREEZE
        ev2 = {
            "session_id": s2,
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:05:00+06:00",
            "received_at": "2026-12-10T22:05:01+06:00",
            "customer": base_customer(),
            "account_id": "A-1",
            "amount": 35000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-55", "bank": "City", "name": "Mule", "first_seen": None},
            "memo": "জরুরি টাকা পাঠালাম",
        }
        r2, _ = await post_event(client, ev2)
        b2 = r2.json()
        assert b2["decision"] == "DECLINE"
        assert "R-FREEZE-BANGLA" in b2["matched_rules"] and "R-DISABLED" not in b2["matched_rules"]
        assert {"type": "FREEZE", "account_id": "A-1"} in b2["actions"]
        assert b2["balance_after"] == 80000

        # Duplicate seq=2 exact replay & payload mismatch
        r2_dup, _ = await post_event(client, ev2)
        assert r2_dup.status_code == 200 and r2_dup.json() == b2

        ev2_mut = dict(ev2, amount=35001)
        r2_mis, _ = await post_event(client, ev2_mut)
        assert r2_mis.status_code == 409 and r2_mis.json().get("error") == "PAYLOAD_MISMATCH"

        # Seq 3: Money-out on frozen account -> ACCOUNT_FROZEN
        r3, _ = await post_event(client, {
            "session_id": s2,
            "seq": 3,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:06:00+06:00",
            "received_at": "2026-12-10T22:06:01+06:00",
            "customer": base_customer(),
            "account_id": "A-1",
            "amount": 1000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-56", "bank": "City", "name": "Other", "first_seen": None},
        })
        assert r3.json()["reason_codes"] == ["ACCOUNT_FROZEN"]

        # Seq 4: Money-in on frozen account -> still allowed
        r4, _ = await post_event(client, {
            "session_id": s2,
            "seq": 4,
            "type": "SALARY_CREDIT",
            "ts": "2026-12-10T22:07:00+06:00",
            "received_at": "2026-12-10T22:07:01+06:00",
            "customer": base_customer(),
            "account_id": "A-1",
            "amount": 20000,
            "source": "Employer",
        })
        assert r4.json()["decision"] == "APPROVE" and r4.json()["balance_after"] == 100000

        # Seq 5: FRAUD verdict on seq=2 marks counterparty X-55 confirmed_fraud
        r5, _ = await post_event(client, {
            "session_id": s2,
            "seq": 5,
            "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T22:08:00+06:00",
            "received_at": "2026-12-10T22:08:01+06:00",
            "ref_seq": 2,
            "verdict": "FRAUD",
        })
        assert r5.json()["decision"] == "ACK"
        print("[PASS] 8-45, 53-55, 61, 65: Rules, Bangla, freeze, money-in, idempotency, verdict")

        # 4. Out-of-order + gap timeout + stale seq + concurrency across sessions
        s3 = "S-VERIFY-3"
        await post_event(client, session_start(s3, rules=[], balance=10000, gap_ms=400))
        r_seq3, _ = await post_event(client, {
            "session_id": s3,
            "seq": 3,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:02:00+06:00",
            "received_at": "2026-12-10T22:02:02+06:00",
            "customer": base_customer(),
            "account_id": "A-1",
            "amount": 2000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-10", "bank": "City", "name": "P", "first_seen": None},
        })
        assert r_seq3.status_code == 200 and r_seq3.json()["balance_after"] == 8000

        # Late seq 2 after gap expired -> 409 STALE_SEQ
        r_late2, _ = await post_event(client, {
            "session_id": s3,
            "seq": 2,
            "type": "TRANSFER",
            "ts": "2026-12-10T22:01:00+06:00",
            "received_at": "2026-12-10T22:01:05+06:00",
            "customer": base_customer(),
            "account_id": "A-1",
            "amount": 1000,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-10", "bank": "City", "name": "P", "first_seen": None},
        })
        assert r_late2.status_code == 409 and r_late2.json().get("error") == "STALE_SEQ"

        # Concurrent load across two independent sessions
        s4 = "S-VERIFY-4"
        await post_event(client, session_start(s4, rules=[], balance=10000))
        tasks = []
        for i in range(15):
            tasks.append(post_event(client, {
                "session_id": s3,
                "seq": 4 + i,
                "type": "TRANSFER",
                "ts": f"2026-12-10T22:10:{i:02d}+06:00",
                "received_at": f"2026-12-10T22:10:{i:02d}+06:00",
                "customer": base_customer(),
                "account_id": "A-1",
                "amount": 100,
                "rail": "NPSB",
                "device_id": "D-1",
                "geo": "Dhaka",
                "counterparty": {"account_id": "X-10", "bank": "City", "name": "P", "first_seen": None},
            }))
        for i in range(15):
            tasks.append(post_event(client, {
                "session_id": s4,
                "seq": 2 + i,
                "type": "TRANSFER",
                "ts": f"2026-12-10T22:10:{i:02d}+06:00",
                "received_at": f"2026-12-10T22:10:{i:02d}+06:00",
                "customer": base_customer(),
                "account_id": "A-1",
                "amount": 200,
                "rail": "NPSB",
                "device_id": "D-1",
                "geo": "Dhaka",
                "counterparty": {"account_id": "X-10", "bank": "City", "name": "P", "first_seen": None},
            }))
        results = await asyncio.gather(*tasks)
        bad = [
            (idx, resp.status_code, round(ms, 1), resp.text[:200])
            for idx, (resp, ms) in enumerate(results)
            if not (resp.status_code in (200, 409) and ms < 8000)
        ]
        assert not bad, f"Concurrent burst failures: {bad}"
        assert any(resp.status_code == 200 for resp, _ in results), "Expected at least one 200 in burst"
        print("[PASS] 46-52, 62-64, 71-72, 83, 86-89: OOO, stale seq, multi-session concurrency & latency")


if __name__ == "__main__":
    asyncio.run(run_checks())