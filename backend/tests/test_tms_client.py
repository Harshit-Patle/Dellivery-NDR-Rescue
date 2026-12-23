import asyncio
import httpx
import pytest
import respx

from app.services.tms_client import (
    SlidingWindowRateLimiter,
    TmsClient,
    make_idempotency_key,
)


def test_deterministic_idempotency_key():
    p1 = {"date": "2026-12-24", "slot": "evening", "note": "ok"}
    p2 = {"slot": "evening", "note": "ok", "date": "2026-12-24"}
    k1 = make_idempotency_key("DLV1", "conv-1", "reattempt", p1)
    k2 = make_idempotency_key("DLV1", "conv-1", "reattempt", p2)
    k3 = make_idempotency_key("DLV1", "conv-1", "reattempt", {"date": "2026-12-25", "slot": "evening", "note": "ok"})
    assert k1 == k2
    assert k1 != k3


@pytest.mark.asyncio
@respx.mock
async def test_retries_on_500_and_429_retry_after():
    route = respx.get("https://mock-tms.local/v1/shipments/AWB1")
    route.side_effect = [
        httpx.Response(500, text="boom"),
        httpx.Response(429, headers={"Retry-After": "0.05"}, text="slow down"),
        httpx.Response(200, json={"awb": "AWB1", "status": "open"}),
    ]
    client = TmsClient("https://mock-tms.local", rate_limit_per_min=100, max_retries=4)
    data = await client.get_shipment(api_key="k1", awb="AWB1")
    assert data["awb"] == "AWB1"
    assert route.call_count == 3


@pytest.mark.asyncio
@respx.mock
async def test_pagination_walks_until_next_page_null():
    respx.get("https://mock-tms.local/v1/ndr", params={"page": "1", "per_page": "2", "status": "open"}).mock(
        return_value=httpx.Response(
            200,
            json={"items": [{"ndr_id": "N1", "awb": "A1"}, {"ndr_id": "N2", "awb": "A2"}], "next_page": 2},
        )
    )
    respx.get("https://mock-tms.local/v1/ndr", params={"page": "2", "per_page": "2", "status": "open"}).mock(
        return_value=httpx.Response(
            200,
            json={"items": [{"ndr_id": "N3", "awb": "A3"}], "next_page": None},
        )
    )
    client = TmsClient("https://mock-tms.local", rate_limit_per_min=100, max_retries=2)
    items = await client.list_all_ndrs(api_key="k1", status="open", per_page=2)
    assert [i["ndr_id"] for i in items] == ["N1", "N2", "N3"]


@pytest.mark.asyncio
@respx.mock
async def test_dropped_write_response_reuses_same_idempotency_key():
    seen_keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_keys.append(request.headers.get("Idempotency-Key", ""))
        if len(seen_keys) == 1:
            # Simulate TMS accepting write then dropping TCP connection
            raise httpx.ReadTimeout("response dropped after write")
        return httpx.Response(200, json={"status": "scheduled", "deduped": True})

    respx.post("https://mock-tms.local/v1/shipments/AWB99/reattempt").mock(side_effect=handler)
    client = TmsClient("https://mock-tms.local", rate_limit_per_min=100, max_retries=3)
    idem = make_idempotency_key("AWB99", "conv-99", "reattempt", {"date": "2026-12-24", "slot": "morning", "note": "x"})
    res = await client.schedule_reattempt(
        api_key="k1",
        awb="AWB99",
        date="2026-12-24",
        slot="morning",
        note="x",
        idempotency_key=idem,
    )
    assert res["deduped"] is True
    assert len(seen_keys) == 2
    assert seen_keys[0] == idem
    assert seen_keys[1] == idem


@pytest.mark.asyncio
async def test_rate_limiter_enforces_window():
    limiter = SlidingWindowRateLimiter(max_calls=2, window_seconds=0.15)
    t0 = asyncio.get_running_loop().time()
    await limiter.acquire("tenant-a")
    await limiter.acquire("tenant-a")
    await limiter.acquire("tenant-a")
    elapsed = asyncio.get_running_loop().time() - t0
    assert elapsed >= 0.12
