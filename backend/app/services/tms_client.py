"""Resilient Dellivery TMS API Client (M2).

Features:
- Per-API-key async token/sliding-window rate limiter (< 30 req/min default)
- Exponential backoff with jitter for 5xx, timeouts, and network errors
- Respects HTTP 429 Retry-After headers
- Pagination helper for GET /v1/ndr (stops when next_page is null)
- Deterministic Idempotency-Key generation & safe retries for write-backs
  (crucial when TMS drops the response after succeeding)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time
from collections import deque
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class TmsError(Exception):
    """Raised when a TMS request fails after retries or receives a 4xx error."""

    def __init__(self, message: str, status_code: int | None = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class SlidingWindowRateLimiter:
    """Thread/task-safe async sliding-window rate limiter per TMS API key."""

    def __init__(self, max_calls: int = 26, window_seconds: float = 60.0):
        self.max_calls = max(1, max_calls)
        self.window_seconds = window_seconds
        self._calls: dict[str, deque[float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _get_lock(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def acquire(self, key: str) -> None:
        lock = self._get_lock(key)
        async with lock:
            now = time.monotonic()
            bucket = self._calls.setdefault(key, deque())
            cutoff = now - self.window_seconds
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_calls:
                wait_for = max(0.05, (bucket[0] + self.window_seconds) - now)
                logger.info("TMS rate limit guard sleeping %.2fs", wait_for)
                await asyncio.sleep(wait_for)
                now = time.monotonic()
                cutoff = now - self.window_seconds
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
            bucket.append(time.monotonic())


def make_idempotency_key(awb: str, conversation_id: str, action: str, payload: dict[str, Any]) -> str:
    """Deterministic idempotency key so retries after dropped responses NEVER double-book."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(f"{awb}:{conversation_id}:{action}:{canonical}".encode("utf-8")).hexdigest()
    return f"dlv-{action}-{digest[:32]}"


class TmsClient:
    def __init__(
        self,
        base_url: str,
        rate_limit_per_min: int = 26,
        max_retries: int = 5,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter(
            max_calls=rate_limit_per_min, window_seconds=60.0
        )

    def _headers(self, api_key: str, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        api_key: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        headers = self._headers(api_key, idempotency_key=idempotency_key)
        last_exc: Exception | None = None

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds,
            transport=self.transport,
        ) as client:
            for attempt in range(self.max_retries + 1):
                await self.rate_limiter.acquire(api_key)
                try:
                    resp = await client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=headers,
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt >= self.max_retries:
                        break
                    delay = self._backoff_delay(attempt)
                    logger.warning(
                        "TMS %s %s network/timeout error (attempt %d/%d), retrying in %.2fs: %s",
                        method,
                        path,
                        attempt + 1,
                        self.max_retries + 1,
                        delay,
                        type(exc).__name__,
                    )
                    await asyncio.sleep(delay)
                    continue

                if resp.status_code == 429:
                    retry_after_raw = resp.headers.get("Retry-After")
                    delay = self._parse_retry_after(retry_after_raw, attempt)
                    if attempt >= self.max_retries:
                        raise TmsError(f"TMS 429 rate limited on {method} {path}", status_code=429, body=resp.text)
                    logger.warning("TMS 429 on %s %s, honoring Retry-After=%.2fs", method, path, delay)
                    await asyncio.sleep(delay)
                    continue

                if 500 <= resp.status_code < 600:
                    if attempt >= self.max_retries:
                        raise TmsError(
                            f"TMS {resp.status_code} on {method} {path} after retries",
                            status_code=resp.status_code,
                            body=resp.text,
                        )
                    delay = self._backoff_delay(attempt)
                    logger.warning(
                        "TMS %d on %s %s (attempt %d/%d), retrying in %.2fs",
                        resp.status_code,
                        method,
                        path,
                        attempt + 1,
                        self.max_retries + 1,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue

                if resp.status_code >= 400:
                    body: Any
                    try:
                        body = resp.json()
                    except ValueError:
                        body = resp.text
                    raise TmsError(
                        f"TMS {resp.status_code} on {method} {path}: {body}",
                        status_code=resp.status_code,
                        body=body,
                    )

                if not resp.content:
                    return {}
                try:
                    return resp.json()
                except ValueError:
                    return {"raw": resp.text}

        raise TmsError(f"TMS {method} {path} failed after retries: {last_exc}")

    @staticmethod
    def _backoff_delay(attempt: int) -> float:
        base = min(8.0, 0.35 * (2**attempt))
        return base + random.uniform(0.05, 0.25)

    @staticmethod
    def _parse_retry_after(raw: str | None, attempt: int) -> float:
        if raw:
            try:
                return max(0.05, min(60.0, float(raw)))
            except ValueError:
                pass
        return min(10.0, 1.0 * (2**attempt))

    # --- Public endpoints ---

    async def create_sandbox_tenant(self, name: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self.transport) as client:
            resp = await client.post(f"{self.base_url}/v1/sandbox/tenants", json={"name": name})
            if resp.status_code >= 400:
                raise TmsError(f"Failed creating sandbox tenant: {resp.text}", status_code=resp.status_code)
            return resp.json()

    async def list_ndr_page(
        self,
        *,
        api_key: str,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        awb: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"page": page, "per_page": per_page}
        if awb:
            params["awb"] = awb
        else:
            params["status"] = status
        data = await self._request("GET", "/v1/ndr", api_key=api_key, params=params)
        if isinstance(data, list):
            return {"items": data, "next_page": None}
        return data

    async def list_all_ndrs(
        self,
        *,
        api_key: str,
        status: str = "open",
        per_page: int = 50,
        start_page: int = 1,
        max_pages: int = 100,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        page: int | None = max(1, start_page)
        pages_fetched = 0
        while page is not None and pages_fetched < max_pages:
            resp = await self.list_ndr_page(api_key=api_key, status=status, page=page, per_page=per_page)
            batch = resp.get("items") or resp.get("data") or resp.get("ndrs") or []
            results.extend(batch)
            pages_fetched += 1
            next_page = resp.get("next_page")
            if not next_page or not batch:
                break
            page = int(next_page)
        return results

    async def get_ndr_by_awb(self, *, api_key: str, awb: str) -> dict[str, Any] | None:
        resp = await self.list_ndr_page(api_key=api_key, awb=awb, page=1, per_page=5)
        batch = resp.get("items") or resp.get("data") or resp.get("ndrs") or []
        if batch:
            for item in batch:
                if item.get("awb") == awb:
                    return item
            return batch[0]
        # Also try open/closed fallback via shipment endpoint
        shipment = await self.get_shipment(api_key=api_key, awb=awb)
        if shipment:
            return shipment
        return None

    async def get_shipment(self, *, api_key: str, awb: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/shipments/{awb}", api_key=api_key)

    async def check_pincode(self, *, api_key: str, pincode: str) -> dict[str, Any]:
        try:
            data = await self._request("GET", f"/v1/pincodes/{pincode}", api_key=api_key)
        except TmsError as exc:
            if exc.status_code in (400, 404):
                return {"pincode": pincode, "serviceable": False, "reason": "not_found"}
            raise
        if isinstance(data, dict):
            serviceable = data.get("serviceable")
            if serviceable is None:
                serviceable = data.get("is_serviceable", True)
            return {**data, "pincode": pincode, "serviceable": bool(serviceable)}
        return {"pincode": pincode, "serviceable": False}

    async def register_webhook(self, *, api_key: str, url: str) -> dict[str, Any]:
        return await self._request("POST", "/v1/webhooks", api_key=api_key, json_body={"url": url})

    async def create_sandbox_ndr(
        self,
        *,
        api_key: str,
        reason_code: str,
        language: str = "en",
        customer_name: str = "Test Customer",
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/v1/sandbox/ndr",
            api_key=api_key,
            json_body={
                "reason_code": reason_code,
                "language": language,
                "customer_name": customer_name,
            },
        )

    # --- Idempotent write-back endpoints ---

    async def schedule_reattempt(
        self,
        *,
        api_key: str,
        awb: str,
        date: str,
        slot: str,
        note: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        payload = {"date": date, "slot": slot, "note": note}
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/reattempt",
            api_key=api_key,
            json_body=payload,
            idempotency_key=idempotency_key,
        )

    async def update_address(
        self,
        *,
        api_key: str,
        awb: str,
        line1: str,
        landmark: str,
        city: str,
        pincode: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/address",
            api_key=api_key,
            json_body=payload,
            idempotency_key=idempotency_key,
        )

    async def switch_to_prepaid(
        self,
        *,
        api_key: str,
        awb: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/payment-mode",
            api_key=api_key,
            json_body={"mode": "prepaid"},
            idempotency_key=idempotency_key,
        )

    async def confirm_rto(
        self,
        *,
        api_key: str,
        awb: str,
        reason: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/rto",
            api_key=api_key,
            json_body={"reason": reason},
            idempotency_key=idempotency_key,
        )

    async def opt_out(
        self,
        *,
        api_key: str,
        awb: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/v1/shipments/{awb}/opt-out",
            api_key=api_key,
            json_body={},
            idempotency_key=idempotency_key,
        )
