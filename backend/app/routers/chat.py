"""Customer WhatsApp-style chat endpoints for live demos & interactive testing."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Conversation, Message, NdrEvent
from app.schemas import ChatMessageRequest, ChatStartRequest, MessageDTO
from app.services.orchestrator import (
    handle_customer_message,
    start_conversation_for_ndr,
    upsert_ndr_event,
)
from app.services.tms_client import TmsError

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("/sessions")
async def create_chat_session(
    body: ChatStartRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    tms_client = request.app.state.tms_client

    if body.create_in_tms and settings.tms_api_key:
        try:
            created = await tms_client.create_sandbox_ndr(
                api_key=settings.tms_api_key,
                reason_code=body.reason_code,
                language=body.language or "en",
                customer_name=body.customer_name,
            )
            ndr_event, _ = upsert_ndr_event(db, created, source="sandbox")
            conv, opener = start_conversation_for_ndr(
                db, ndr_event, tms_api_key=settings.tms_api_key, is_eval=False
            )
            return {
                "conversation_id": conv.id,
                "awb": conv.awb,
                "brand": conv.brand,
                "reason_code": conv.reason_code,
                "language": conv.language,
                "state": conv.state,
                "messages": [_msg_dto(opener)],
            }
        except TmsError as exc:
            raise HTTPException(status_code=502, detail=f"TMS sandbox create failed: {exc}") from exc

    awb = body.awb or f"DLVDEMO{uuid.uuid4().hex[:6].upper()}"
    payload = {
        "ndr_id": f"NDRDEMO-{uuid.uuid4().hex[:8].upper()}",
        "awb": awb,
        "brand": body.brand,
        "reason_code": body.reason_code,
        "courier_remark": f"Demo NDR ({body.reason_code})",
        "attempt_no": 1,
        "payment_mode": "COD",
        "cod_amount": body.cod_amount,
        "customer": {
            "name": body.customer_name,
            "phone": body.customer_phone,
            "preferred_language": body.language,
        },
        "address": {
            "line1": body.address_line1,
            "city": body.city,
            "pincode": body.pincode,
        },
    }
    ndr_event, _ = upsert_ndr_event(db, payload, source="demo")
    conv, opener = start_conversation_for_ndr(
        db,
        ndr_event,
        tms_api_key=settings.tms_api_key or None,
        is_eval=False,
    )
    return {
        "conversation_id": conv.id,
        "awb": conv.awb,
        "brand": conv.brand,
        "reason_code": conv.reason_code,
        "language": conv.language,
        "state": conv.state,
        "messages": [_msg_dto(opener)],
    }


@router.get("/sessions/{conversation_id}")
def get_chat_session(conversation_id: str, db: Session = Depends(get_db)) -> dict:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    ndr = db.get(NdrEvent, conv.ndr_event_id)
    msgs = db.execute(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at)
    ).scalars().all()
    return {
        "conversation_id": conv.id,
        "awb": conv.awb,
        "brand": conv.brand,
        "reason_code": conv.reason_code,
        "cod_amount": ndr.cod_amount if ndr else 0,
        "language": conv.language,
        "state": conv.state,
        "status": conv.status,
        "outcome": conv.outcome,
        "opted_out": conv.opted_out,
        "human_takeover": conv.human_takeover,
        "messages": [_msg_dto(m) for m in msgs],
    }


@router.post("/sessions/{conversation_id}/messages")
async def send_chat_message(
    conversation_id: str,
    body: ChatMessageRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    settings = get_settings()
    tms_client = request.app.state.tms_client
    replies = await handle_customer_message(
        db,
        settings=settings,
        tms_client=tms_client,
        conv=conv,
        text=body.text,
    )
    db.refresh(conv)
    return {
        "conversation_id": conv.id,
        "state": conv.state,
        "status": conv.status,
        "outcome": conv.outcome,
        "language": conv.language,
        "opted_out": conv.opted_out,
        "human_takeover": conv.human_takeover,
        "messages": [_msg_dto(m) for m in replies],
    }


def _msg_dto(m: Message) -> dict:
    return MessageDTO(
        id=m.id,
        role=m.role,
        text=m.text,
        masked_text=m.masked_text,
        language=m.language,
        meta=m.meta or {},
        created_at=m.created_at,
    ).model_dump()
