"""TMS webhook receiver (supplements polling; dedupes by ndr_id)."""

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.services.orchestrator import start_conversation_for_ndr, upsert_ndr_event

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])


@router.post("/tms")
def receive_tms_webhook(payload: dict[str, Any], db: Session = Depends(get_db)) -> dict:
    event_data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    ev, is_new = upsert_ndr_event(db, event_data, source="webhook")
    conversation_id = None
    if is_new:
        conv, _ = start_conversation_for_ndr(
            db,
            ev,
            tms_api_key=get_settings().tms_api_key or None,
            is_eval=False,
        )
        conversation_id = conv.id
    return {"accepted": True, "deduped": not is_new, "ndr_id": ev.ndr_id, "conversation_id": conversation_id}
