"""Ops Console API (M5): live list with filters, detail+timeline, takeover, metrics, seed/sync."""

from __future__ import annotations

import json
import statistics
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import (
    Conversation,
    IdempotentWrite,
    LlmUsageLog,
    Message,
    NdrEvent,
    TimelineEvent,
)
from app.schemas import (
    ConversationDetailDTO,
    ConversationSummaryDTO,
    MessageDTO,
    OpsMetricsDTO,
    TimelineEventDTO,
)
from app.services.orchestrator import (
    add_timeline,
    send_single_reminder_or_escalate,
    start_conversation_for_ndr,
    upsert_ndr_event,
    utcnow,
)
from app.services.pii import build_mask_context, mask_name_display, mask_phone_display
from app.services.poller import sync_open_ndrs_once

router = APIRouter(prefix="/api/ops", tags=["ops"])


class HumanReplyRequest(BaseModel):
    text: str


@router.get("/metrics", response_model=OpsMetricsDTO)
def get_metrics(db: Session = Depends(get_db)) -> OpsMetricsDTO:
    convs = db.execute(select(Conversation)).scalars().all()
    total_ndrs = db.execute(select(func.count(NdrEvent.id))).scalar() or 0
    contacted = len(convs)
    resolved_convs = [c for c in convs if c.state == "RESOLVED"]
    rescued_convs = [c for c in resolved_convs if c.outcome in ("reattempt", "address_update", "prepaid")]
    rto_convs = [c for c in resolved_convs if c.outcome == "rto"]
    opted_out = sum(1 for c in convs if c.opted_out)
    needs_ops = sum(1 for c in convs if c.state == "NEEDS_OPS")
    human_takeover = sum(1 for c in convs if c.human_takeover)

    durations_min: list[float] = []
    for c in resolved_convs:
        if c.resolved_at and c.created_at:
            delta = (c.resolved_at - c.created_at).total_seconds() / 60.0
            if delta >= 0:
                durations_min.append(round(delta, 2))
    median_ttr = round(statistics.median(durations_min), 2) if durations_min else None

    total_cost = float(db.execute(select(func.coalesce(func.sum(LlmUsageLog.cost_inr), 0.0))).scalar() or 0.0)
    cost_per_rescued = round(total_cost / len(rescued_convs), 4) if rescued_convs else None

    dup_prevented = int(
        db.execute(
            select(func.count(TimelineEvent.id)).where(TimelineEvent.event_type == "write_deduped")
        ).scalar()
        or 0
    )

    return OpsMetricsDTO(
        total_ndrs=total_ndrs,
        contacted=contacted,
        resolved=len(resolved_convs),
        rescued=len(rescued_convs),
        rto_confirmed=len(rto_convs),
        opted_out=opted_out,
        needs_ops=needs_ops,
        human_takeover=human_takeover,
        rescued_pct=round((len(rescued_convs) / contacted) * 100.0, 1) if contacted else 0.0,
        contact_rate_pct=round((contacted / total_ndrs) * 100.0, 1) if total_ndrs else 0.0,
        median_time_to_resolve_minutes=median_ttr,
        total_llm_cost_inr=round(total_cost, 4),
        cost_per_rescued_inr=cost_per_rescued,
        duplicate_writes_prevented=dup_prevented,
        by_reason=dict(Counter(c.reason_code for c in convs)),
        by_language=dict(Counter(c.language for c in convs)),
        by_outcome=dict(Counter((c.outcome or "pending") for c in convs)),
    )


@router.get("/conversations", response_model=list[ConversationSummaryDTO])
def list_conversations(
    status: str | None = Query(default=None),
    reason_code: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    language: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
) -> list[ConversationSummaryDTO]:
    stmt = (
        select(Conversation, NdrEvent)
        .join(NdrEvent, Conversation.ndr_event_id == NdrEvent.id)
        .order_by(desc(Conversation.updated_at))
    )
    if status and status != "all":
        stmt = stmt.where(Conversation.status == status)
    if reason_code and reason_code != "all":
        stmt = stmt.where(Conversation.reason_code == reason_code)
    if brand and brand != "all":
        stmt = stmt.where(Conversation.brand == brand)
    if language and language != "all":
        stmt = stmt.where(Conversation.language == language)
    if q:
        needle = f"%{q.strip()}%"
        stmt = stmt.where((Conversation.awb.ilike(needle)) | (NdrEvent.ndr_id.ilike(needle)) | (Conversation.brand.ilike(needle)))

    rows = db.execute(stmt.limit(limit)).all()
    summaries: list[ConversationSummaryDTO] = []
    for conv, ndr in rows:
        last_msg = db.execute(
            select(Message)
            .where(Message.conversation_id == conv.id)
            .order_by(desc(Message.created_at))
            .limit(1)
        ).scalar_one_or_none()
        summaries.append(
            ConversationSummaryDTO(
                id=conv.id,
                awb=conv.awb,
                ndr_id=ndr.ndr_id,
                brand=conv.brand,
                reason_code=conv.reason_code,
                language=conv.language,
                state=conv.state,
                status=conv.status,
                outcome=conv.outcome,
                cod_amount=ndr.cod_amount,
                city=ndr.address_city,
                attempt_no=ndr.attempt_no,
                reminder_sent=conv.reminder_sent,
                opted_out=conv.opted_out,
                human_takeover=conv.human_takeover,
                customer_name_masked=mask_name_display(ndr.customer_name),
                customer_phone_masked=mask_phone_display(ndr.customer_phone),
                last_message_preview=(last_msg.masked_text[:110] if last_msg else ""),
                created_at=conv.created_at,
                updated_at=conv.updated_at,
                resolved_at=conv.resolved_at,
            )
        )
    return summaries


@router.get("/conversations/{conversation_id}", response_model=ConversationDetailDTO)
def get_conversation_detail(conversation_id: str, db: Session = Depends(get_db)) -> ConversationDetailDTO:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    ndr = db.get(NdrEvent, conv.ndr_event_id)
    assert ndr is not None

    msgs = db.execute(
        select(Message).where(Message.conversation_id == conv.id).order_by(Message.created_at)
    ).scalars().all()
    timeline = db.execute(
        select(TimelineEvent)
        .where(TimelineEvent.awb == conv.awb)
        .order_by(TimelineEvent.created_at)
    ).scalars().all()
    total_cost = float(
        db.execute(
            select(func.coalesce(func.sum(LlmUsageLog.cost_inr), 0.0)).where(
                LlmUsageLog.conversation_id == conv.id
            )
        ).scalar()
        or 0.0
    )

    last_msg = msgs[-1] if msgs else None
    summary = ConversationSummaryDTO(
        id=conv.id,
        awb=conv.awb,
        ndr_id=ndr.ndr_id,
        brand=conv.brand,
        reason_code=conv.reason_code,
        language=conv.language,
        state=conv.state,
        status=conv.status,
        outcome=conv.outcome,
        cod_amount=ndr.cod_amount,
        city=ndr.address_city,
        attempt_no=ndr.attempt_no,
        reminder_sent=conv.reminder_sent,
        opted_out=conv.opted_out,
        human_takeover=conv.human_takeover,
        customer_name_masked=mask_name_display(ndr.customer_name),
        customer_phone_masked=mask_phone_display(ndr.customer_phone),
        last_message_preview=(last_msg.masked_text[:110] if last_msg else ""),
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        resolved_at=conv.resolved_at,
    )
    return ConversationDetailDTO(
        conversation=summary,
        customer_name=mask_name_display(ndr.customer_name),
        customer_phone=mask_phone_display(ndr.customer_phone),
        address_line1="[Masked in ops view — stored securely for TMS write-back]",
        address_city=ndr.address_city,
        address_pincode=ndr.address_pincode,
        courier_remark=ndr.courier_remark,
        items=ndr.items or [],
        pending_action=conv.pending_action,
        resolved_payload=conv.resolved_payload,
        messages=[
            MessageDTO(
                id=m.id,
                role=m.role,
                text=m.text,
                masked_text=m.masked_text,
                language=m.language,
                meta=m.meta or {},
                created_at=m.created_at,
            )
            for m in msgs
        ],
        timeline=[
            TimelineEventDTO(
                id=t.id,
                awb=t.awb,
                event_type=t.event_type,
                summary=t.summary,
                details=t.details or {},
                created_at=t.created_at,
            )
            for t in timeline
        ],
        total_cost_inr=round(total_cost, 4),
    )


@router.post("/conversations/{conversation_id}/takeover")
def takeover_conversation(conversation_id: str, db: Session = Depends(get_db)) -> dict:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.human_takeover = True
    conv.state = "HUMAN_TAKEOVER"
    conv.status = "human_takeover"
    add_timeline(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="human_takeover",
        summary="Ops agent took over the conversation",
        details={},
    )
    db.commit()
    return {"conversation_id": conv.id, "human_takeover": True, "status": conv.status}


@router.post("/conversations/{conversation_id}/release")
def release_conversation(conversation_id: str, db: Session = Depends(get_db)) -> dict:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.human_takeover = False
    if not conv.opted_out and conv.outcome not in ("reattempt", "address_update", "prepaid", "rto"):
        conv.state = "COLLECTING"
        conv.status = "awaiting_reply"
    add_timeline(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="human_released",
        summary="Conversation released back to AI agent",
        details={},
    )
    db.commit()
    return {"conversation_id": conv.id, "human_takeover": False, "status": conv.status}


@router.post("/conversations/{conversation_id}/reply")
def human_reply(
    conversation_id: str,
    body: HumanReplyRequest,
    db: Session = Depends(get_db),
) -> dict:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.opted_out:
        raise HTTPException(status_code=400, detail="Customer opted out (STOP) — cannot message")
    ndr = db.get(NdrEvent, conv.ndr_event_id)
    assert ndr is not None
    ctx = build_mask_context(
        customer_name=ndr.customer_name,
        customer_phone=ndr.customer_phone,
        address_line1=ndr.address_line1,
    )
    conv.human_takeover = True
    conv.state = "HUMAN_TAKEOVER"
    conv.status = "human_takeover"
    msg = Message(
        conversation_id=conv.id,
        role="human_ops",
        text=body.text,
        masked_text=ctx.mask_text(body.text),
        language=conv.language,
        meta={"sender": "ops_desk"},
    )
    db.add(msg)
    conv.last_agent_at = utcnow()
    add_timeline(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="human_message_sent",
        summary="Ops agent sent manual reply",
        details={"masked_preview": msg.masked_text[:180]},
    )
    db.commit()
    db.refresh(msg)
    return {
        "message": MessageDTO(
            id=msg.id,
            role=msg.role,
            text=msg.text,
            masked_text=msg.masked_text,
            language=msg.language,
            meta=msg.meta or {},
            created_at=msg.created_at,
        ).model_dump()
    }


@router.post("/conversations/{conversation_id}/remind")
def trigger_reminder(conversation_id: str, db: Session = Depends(get_db)) -> dict:
    conv = db.get(Conversation, conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return send_single_reminder_or_escalate(db, conv)


@router.post("/sync-tms")
async def trigger_tms_sync(request: Request) -> dict:
    settings = get_settings()
    stats = await sync_open_ndrs_once(settings, request.app.state.tms_client, max_pages=3)
    return stats


@router.post("/seed-pilot")
def seed_pilot_sample(limit: int = Query(default=25, ge=1, le=200), db: Session = Depends(get_db)) -> dict:
    """Seed sample NDRs from the local pilot pack so the ops console has realistic live rows."""
    settings = get_settings()
    ndr_path = Path(settings.pilot_pack_dir) / "ndr_events.jsonl"
    if not ndr_path.exists():
        raise HTTPException(
            status_code=404,
            detail="Pilot pack dataset is not bundled in this deployment. Use 'Sync TMS' or 'WhatsApp Chat Demo' instead.",
        )
    created = 0
    with ndr_path.open(encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx >= limit:
                break
            payload = json.loads(line)
            ev, is_new = upsert_ndr_event(db, payload, source="seed")
            if is_new:
                start_conversation_for_ndr(db, ev, tms_api_key=settings.tms_api_key or None, is_eval=False)
                created += 1
    return {"seeded": created}


@router.get("/writes")
def list_idempotent_writes(limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(
        select(IdempotentWrite).order_by(desc(IdempotentWrite.updated_at)).limit(limit)
    ).scalars().all()
    return [
        {
            "idempotency_key": r.idempotency_key,
            "awb": r.awb,
            "action": r.action,
            "status": r.status,
            "attempts": r.attempts,
            "last_error": r.last_error,
            "updated_at": r.updated_at,
        }
        for r in rows
    ]
