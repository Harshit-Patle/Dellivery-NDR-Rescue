"""FastAPI entrypoint for Dellivery NDR Rescue."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db import init_db
from app.routers import brands, chat, eval as eval_router, ops, webhooks
from app.services.poller import run_poller_loop
from app.services.tms_client import TmsClient

settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
# Prevent httpx INFO logs from leaking query-string API keys (e.g., ?key=...) in logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    tms_client = TmsClient(
        base_url=settings.tms_base_url,
        rate_limit_per_min=settings.tms_rate_limit_per_min,
        max_retries=settings.tms_max_retries,
        timeout_seconds=settings.tms_timeout_seconds,
    )
    app.state.tms_client = tms_client

    stop_event = asyncio.Event()
    poller_task = None
    if settings.enable_poller and settings.tms_api_key:
        poller_task = asyncio.create_task(run_poller_loop(settings, tms_client, stop_event))

    try:
        yield
    finally:
        stop_event.set()
        if poller_task:
            poller_task.cancel()
            try:
                await poller_task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title="Dellivery NDR Rescue API",
    version="1.0.0",
    description="Multilingual NDR rescue agent, resilient TMS client, ops console & eval hooks.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(eval_router.router)
app.include_router(chat.router)
app.include_router(ops.router)
app.include_router(brands.router)
app.include_router(webhooks.router)


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "eval_api_enabled": settings.enable_eval_api,
        "poller_enabled": settings.enable_poller,
        "llm_provider": settings.llm_provider,
    }
