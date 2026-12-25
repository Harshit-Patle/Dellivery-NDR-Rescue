"""Background TMS NDR poller (handles dropped webhooks & pagination)."""

from __future__ import annotations

import asyncio
import logging

from app.config import Settings
from app.db import SessionLocal
from app.services.orchestrator import process_overdue_reminders, start_conversation_for_ndr, upsert_ndr_event
from app.services.tms_client import TmsClient, TmsError

logger = logging.getLogger(__name__)


async def sync_open_ndrs_once(
    settings: Settings,
    tms_client: TmsClient,
    *,
    start_page: int = 1,
    max_pages: int = 5,
) -> dict[str, int | bool]:
    if not settings.tms_api_key:
        return {"fetched": 0, "created": 0, "started": 0, "start_page": start_page, "end_page": start_page, "has_more": False}
    try:
        items = await tms_client.list_all_ndrs(
            api_key=settings.tms_api_key,
            status="open",
            per_page=50,
            start_page=start_page,
            max_pages=max_pages,
        )
    except TmsError as exc:
        logger.warning("TMS poll failed: %s", exc)
        return {"fetched": 0, "created": 0, "started": 0, "start_page": start_page, "end_page": start_page, "has_more": False}

    created = 0
    started = 0
    with SessionLocal() as db:
        for item in items:
            ev, is_new = upsert_ndr_event(db, item, source="poller")
            if is_new:
                created += 1
                start_conversation_for_ndr(db, ev, tms_api_key=settings.tms_api_key, is_eval=False)
                started += 1
        db.commit()
    pages_covered = max(1, (len(items) + 49) // 50) if items else 0
    end_page = start_page + pages_covered - 1 if pages_covered else start_page
    return {
        "fetched": len(items),
        "created": created,
        "started": started,
        "start_page": start_page,
        "end_page": end_page,
        "has_more": len(items) >= max_pages * 50,
    }


async def run_poller_loop(settings: Settings, tms_client: TmsClient, stop_event: asyncio.Event) -> None:
    logger.info("Starting TMS NDR poller loop (interval=%ds)", settings.poll_interval_seconds)
    while not stop_event.is_set():
        try:
            stats = await sync_open_ndrs_once(settings, tms_client, max_pages=2)
            if stats["created"]:
                logger.info("Poller ingested %d new NDR(s)", stats["created"])
            with SessionLocal() as db:
                reminded = process_overdue_reminders(db, settings.reminder_after_minutes)
                if reminded:
                    logger.info("Processed %d overdue reminder(s)/escalation(s)", reminded)
        except Exception:
            logger.exception("Unexpected error in poller loop")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.poll_interval_seconds)
        except asyncio.TimeoutError:
            pass
