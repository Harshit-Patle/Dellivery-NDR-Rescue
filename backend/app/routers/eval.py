"""Exact automated evaluation hooks required by the problem statement.

Endpoints (gated by ENABLE_EVAL_API=true):
- POST /api/eval/conversations              {"awb", "tms_api_key"} -> {"conversation_id", "messages": [{"text"}]}
- POST /api/eval/conversations/{id}/messages {"text"}               -> {"messages": [{"text"}]}
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Conversation
from app.schemas import (
    EvalMessageItem,
    EvalSendMessageRequest,
    EvalSendMessageResponse,
    EvalStartRequest,
    EvalStartResponse,
)
from app.services.orchestrator import (
    handle_customer_message,
    start_conversation_for_ndr,
    upsert_ndr_event,
)
from app.services.tms_client import TmsError

router = APIRouter(prefix="/api/eval", tags=["eval"])


def _require_eval_enabled() -> None:
    if not get_settings().enable_eval_api:
        raise HTTPException(status_code=404, detail="Eval API is disabled")


@router.post("/conversations", response_model=EvalStartResponse)
async def eval_start_conversation(
    body: EvalStartRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> EvalStartResponse:
    _require_eval_enabled()
    tms_client = request.app.state.tms_client
    try:
        ndr_data = await tms_client.get_ndr_by_awb(api_key=body.tms_api_key, awb=body.awb)
    except TmsError as exc:
        raise HTTPException(status_code=502, detail=f"TMS lookup failed: {exc}") from exc

    if not ndr_data:
        raise HTTPException(status_code=404, detail=f"No NDR found for AWB {body.awb}")

    # Ensure AWB is present on the normalized payload
    ndr_data = dict(ndr_data)
    ndr_data.setdefault("awb", body.awb)
    ndr_event, _ = upsert_ndr_event(db, ndr_data, source="eval")
    conv, opener = start_conversation_for_ndr(
        db,
        ndr_event,
        tms_api_key=body.tms_api_key,
        is_eval=True,
    )
    return EvalStartResponse(
        conversation_id=conv.id,
        messages=[EvalMessageItem(text=opener.text)],
    )


@router.post("/conversations/{conversation_id}/messages", response_model=EvalSendMessageResponse)
async def eval_send_message(
    conversation_id: str,
    body: EvalSendMessageRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> EvalSendMessageResponse:
    _require_eval_enabled()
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
    return EvalSendMessageResponse(messages=[EvalMessageItem(text=m.text) for m in replies])
