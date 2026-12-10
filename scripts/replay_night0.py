import asyncio
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.main import app

BASE_URL = sys.argv[1] if len(sys.argv) > 1 else None
NIGHT0_PATH = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "Night_Watch_Night_0.json"

GRADED_FIELDS = ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts")


def assert_matches(seq: int, expected_status: int, expected_body: dict, resp: httpx.Response) -> None:
    assert resp.status_code == expected_status, (
        f"seq {seq}: status {resp.status_code} != {expected_status}, body={resp.text}"
    )
    actual = resp.json()
    for key in GRADED_FIELDS:
        if key in expected_body:
            assert actual.get(key) == expected_body[key], (
                f"seq {seq} field '{key}':\n  actual:   {actual.get(key)}\n  expected: {expected_body[key]}"
            )
    print(f"  [PASS] seq={seq} ({actual.get('decision')})")


async def send_delivery(client: httpx.AsyncClient, delivery: dict) -> tuple[dict, httpx.Response]:
    resp = await client.post("/decide", json=delivery["event"])
    return delivery, resp


async def main() -> None:
    data = json.loads(NIGHT0_PATH.read_text(encoding="utf-8"))
    deliveries = data["deliveries"]
    by_seq = {d["event"]["seq"]: d for d in deliveries}

    client_kwargs = (
        {"base_url": BASE_URL, "timeout": 10.0}
        if BASE_URL
        else {"transport": httpx.ASGITransport(app=app), "base_url": "http://test", "timeout": 10.0}
    )

    async with httpx.AsyncClient(**client_kwargs) as client:
        health = await client.get("/health")
        assert health.status_code == 200 and health.json() == {"status": "ok"}
        print("[PASS] GET /health")

        i = 0
        while i < len(deliveries):
            d = deliveries[i]
            if d.get("wave") == "ooo":
                block_id = d["block"]
                order = data["waves"][block_id]["order"]
                tasks = []
                for idx, seq in enumerate(order):
                    if idx > 0:
                        await asyncio.sleep(0.05)
                    tasks.append(asyncio.create_task(send_delivery(client, by_seq[seq])))
                results = await asyncio.gather(*tasks)
                for item, resp in results:
                    assert_matches(item["event"]["seq"], item["status"], item["body"], resp)
                i += len(order)
            else:
                _, resp = await send_delivery(client, d)
                assert_matches(d["event"]["seq"], d["status"], d["body"], resp)
                i += 1

    print("\nALL NIGHT 0 CHECKS PASSED!")


if __name__ == "__main__":
    asyncio.run(main())