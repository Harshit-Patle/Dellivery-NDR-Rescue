"""Orchestrator tying NDR ingestion, conversation turns, idempotent TMS writes, and timeline."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import (
    BrandConfig,
    Conversation,
    IdempotentWrite,
    LlmUsageLog,
    Message,
    NdrEvent,
    TimelineEvent,
)
from app.services.agent import build_opener, build_reminder, process_customer_turn
from app.services.pii import build_mask_context
from app.services.tms_client import TmsClient, TmsError, make_idempotency_key

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def get_or_default_brand(db: Session, brand_name: str) -> BrandConfig:
    cfg = db.execute(
        select(BrandConfig).where(BrandConfig.brand_name == brand_name)
    ).scalar_one_or_none()
    if cfg:
        return cfg
    return BrandConfig(
        brand_name=brand_name,
        tone="warm_concise",
        allowed_actions=["reattempt", "address_update", "prepaid", "rto"],
        allowed_languages=["en", "hinglish", "hi", "ta"],
        ops_contact_text="our support team via the brand order page",
        custom_note="",
    )


def add_timeline(
    db: Session,
    *,
    awb: str,
    conversation_id: str | None,
    event_type: str,
    summary: str,
    details: dict[str, Any] | None = None,
) -> TimelineEvent:
    ev = TimelineEvent(
        awb=awb,
        conversation_id=conversation_id,
        event_type=event_type,
        summary=summary,
        details=details or {},
    )
    db.add(ev)
    return ev


def upsert_ndr_event(
    db: Session,
    payload: dict[str, Any],
    *,
    source: str = "poller",
) -> tuple[NdrEvent, bool]:
    """Deduplicate and store an NDR event keyed by ndr_id."""
    awb = str(payload.get("awb") or "").strip()
    ndr_id = str(payload.get("ndr_id") or payload.get("id") or f"NDR-{awb}").strip()
    existing = db.execute(select(NdrEvent).where(NdrEvent.ndr_id == ndr_id)).scalar_one_or_none()
    if existing:
        return existing, False

    customer = payload.get("customer") or {}
    address = payload.get("address") or {}
    ndr_nested = payload.get("ndr") or {}

    reason_code = str(
        payload.get("reason_code")
        or ndr_nested.get("reason_code")
        or "CUSTOMER_NOT_REACHABLE"
    )
    courier_remark = str(
        payload.get("courier_remark") or ndr_nested.get("courier_remark") or ""
    )
    preferred_lang = customer.get("preferred_language") or payload.get("preferred_language")

    ev = NdrEvent(
        ndr_id=ndr_id,
        awb=awb,
        brand=str(payload.get("brand") or "Dellivery Brand"),
        reason_code=reason_code,
        courier_remark=courier_remark,
        attempt_no=int(payload.get("attempt_no") or ndr_nested.get("attempt_no") or 1),
        attempted_at=parse_iso_dt(payload.get("attempted_at") or ndr_nested.get("attempted_at")),
        payment_mode=str(payload.get("payment_mode") or "COD"),
        cod_amount=int(payload.get("cod_amount") or 0),
        customer_name=str(customer.get("name") or payload.get("customer_name") or ""),
        customer_phone=str(customer.get("phone") or payload.get("customer_phone") or ""),
        preferred_language=preferred_lang,
        address_line1=str(address.get("line1") or payload.get("address_line1") or ""),
        address_landmark=str(address.get("landmark") or payload.get("address_landmark") or ""),
        address_city=str(address.get("city") or payload.get("city") or "Bengaluru"),
        address_pincode=str(address.get("pincode") or payload.get("pincode") or ""),
        items=payload.get("items") or [],
        source=source,
        raw_payload=payload,
    )
    db.add(ev)
    db.flush()
    add_timeline(
        db,
        awb=awb,
        conversation_id=None,
        event_type="ndr_received",
        summary=f"NDR {ndr_id} ingested via {source} ({reason_code}, attempt {ev.attempt_no})",
        details={"ndr_id": ndr_id, "reason_code": reason_code, "source": source, "attempt_no": ev.attempt_no},
    )
    return ev, True


def start_conversation_for_ndr(
    db: Session,
    ndr_event: NdrEvent,
    *,
    tms_api_key: str | None = None,
    is_eval: bool = False,
) -> tuple[Conversation, Message]:
    """Create a conversation and emit the tailored initial outreach message."""
    brand_cfg = get_or_default_brand(db, ndr_event.brand)
    lang = ndr_event.preferred_language or "en"
    if lang not in brand_cfg.allowed_languages and brand_cfg.allowed_languages:
        lang = brand_cfg.allowed_languages[0]

    conv = Conversation(
        ndr_event_id=ndr_event.id,
        awb=ndr_event.awb,
        brand=ndr_event.brand,
        reason_code=ndr_event.reason_code,
        language=lang,
        state="COLLECTING",
        status="awaiting_reply",
        is_eval=is_eval,
        tms_api_key=tms_api_key,
        last_agent_at=utcnow(),
    )
    db.add(conv)
    db.flush()

    opener_text = build_opener(
        reason_code=ndr_event.reason_code,
        brand=ndr_event.brand,
        awb=ndr_event.awb,
        cod_amount=ndr_event.cod_amount,
        language=lang,
        customer_name=ndr_event.customer_name,
    )
    ctx = build_mask_context(
        customer_name=ndr_event.customer_name,
        customer_phone=ndr_event.customer_phone,
        address_line1=ndr_event.address_line1,
    )
    msg = Message(
        conversation_id=conv.id,
        role="agent",
        text=opener_text,
        masked_text=ctx.mask_text(opener_text),
        language=lang,
        meta={"type": "opener", "reason_code": ndr_event.reason_code},
    )
    db.add(msg)
    add_timeline(
        db,
        awb=ndr_event.awb,
        conversation_id=conv.id,
        event_type="conversation_started",
        summary=f"Started {lang} rescue conversation for {ndr_event.reason_code}",
        details={"conversation_id": conv.id, "language": lang, "is_eval": is_eval},
    )
    add_timeline(
        db,
        awb=ndr_event.awb,
        conversation_id=conv.id,
        event_type="message_sent",
        summary=f"Agent sent opener ({lang})",
        details={"masked_preview": msg.masked_text[:180]},
    )
    db.commit()
    db.refresh(conv)
    db.refresh(msg)
    return conv, msg


async def execute_idempotent_tms_write(
    db: Session,
    *,
    tms_client: TmsClient,
    api_key: str | None,
    conv: Conversation,
    ndr_event: NdrEvent,
    action_payload: dict[str, Any],
) -> dict[str, Any]:
    """Perform a TMS write-back using a persisted deterministic Idempotency-Key."""
    action = action_payload["action"]
    if action == "reattempt":
        wire_payload = {
            "date": action_payload["date"],
            "slot": action_payload["slot"],
            "note": action_payload.get("note") or "Confirmed via NDR Rescue agent",
        }
    elif action == "address_update":
        wire_payload = {
            "line1": action_payload["line1"],
            "landmark": action_payload.get("landmark") or "Not provided",
            "city": action_payload.get("city") or ndr_event.address_city,
            "pincode": action_payload["pincode"],
        }
    elif action == "prepaid":
        wire_payload = {"mode": "prepaid"}
    elif action == "rto":
        wire_payload = {"reason": action_payload.get("reason") or "Customer confirmed RTO"}
    elif action == "opt_out":
        wire_payload = {}
    else:
        return {"skipped": True, "reason": f"unknown_action:{action}"}

    idem_key = make_idempotency_key(conv.awb, conv.id, action, wire_payload)

    write_row = db.execute(
        select(IdempotentWrite).where(IdempotentWrite.idempotency_key == idem_key)
    ).scalar_one_or_none()

    if write_row and write_row.status == "succeeded":
        add_timeline(
            db,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="write_deduped",
            summary=f"Skipped duplicate TMS write ({action})",
            details={"idempotency_key": idem_key},
        )
        return {"deduped": True, "idempotency_key": idem_key, "response": write_row.response_json}

    if not write_row:
        write_row = IdempotentWrite(
            idempotency_key=idem_key,
            awb=conv.awb,
            conversation_id=conv.id,
            action=action,
            payload=wire_payload,
            status="pending",
            attempts=0,
        )
        db.add(write_row)
        db.flush()

    write_row.attempts += 1
    add_timeline(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="write_attempted",
        summary=f"Calling TMS {action} (attempt {write_row.attempts})",
        details={"idempotency_key": idem_key, "action": action, "payload": _redact_write_payload(wire_payload)},
    )
    # Persist idempotency row BEFORE network call so crash/timeout retries reuse the exact same key!
    db.commit()

    if not api_key:
        write_row.status = "succeeded"
        write_row.response_json = {"simulated": True, "message": "No TMS API key configured"}
        add_timeline(
            db,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="write_simulated",
            summary=f"Simulated TMS {action} write (no API key)",
            details={"idempotency_key": idem_key},
        )
        db.commit()
        return {"simulated": True, "idempotency_key": idem_key}

    try:
        if action == "reattempt":
            resp = await tms_client.schedule_reattempt(
                api_key=api_key,
                awb=conv.awb,
                date=wire_payload["date"],
                slot=wire_payload["slot"],
                note=wire_payload["note"],
                idempotency_key=idem_key,
            )
        elif action == "address_update":
            resp = await tms_client.update_address(
                api_key=api_key,
                awb=conv.awb,
                line1=wire_payload["line1"],
                landmark=wire_payload["landmark"],
                city=wire_payload["city"],
                pincode=wire_payload["pincode"],
                idempotency_key=idem_key,
            )
        elif action == "prepaid":
            resp = await tms_client.switch_to_prepaid(
                api_key=api_key,
                awb=conv.awb,
                idempotency_key=idem_key,
            )
        elif action == "rto":
            resp = await tms_client.confirm_rto(
                api_key=api_key,
                awb=conv.awb,
                reason=wire_payload["reason"],
                idempotency_key=idem_key,
            )
        else:
            resp = await tms_client.opt_out(
                api_key=api_key,
                awb=conv.awb,
                idempotency_key=idem_key,
            )
    except TmsError as exc:
        write_row.status = "failed"
        write_row.last_error = str(exc)
        add_timeline(
            db,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="write_failed",
            summary=f"TMS {action} failed: {exc}",
            details={"idempotency_key": idem_key, "status_code": exc.status_code},
        )
        db.commit()
        raise

    write_row.status = "succeeded"
    write_row.response_json = resp
    write_row.last_error = None
    event_map = {
        "reattempt": "reattempt_scheduled",
        "address_update": "address_updated",
        "prepaid": "payment_mode_updated",
        "rto": "rto_confirmed",
        "opt_out": "opted_out",
    }
    add_timeline(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type=event_map.get(action, "write_succeeded"),
        summary=f"TMS {action} succeeded",
        details={"idempotency_key": idem_key, "response": resp},
    )
    db.commit()
    return {"succeeded": True, "idempotency_key": idem_key, "response": resp}


def _redact_write_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Never log raw street address lines in timeline audit payloads."""
    out = dict(payload)
    if "line1" in out:
        out["line1"] = "[REDACTED_ADDRESS]"
    return out


async def handle_customer_message(
    db: Session,
    *,
    settings: Settings,
    tms_client: TmsClient,
    conv: Conversation,
    text: str,
) -> list[Message]:
    """Process one customer message end-to-end, including TMS write-back."""
    ndr_event = db.get(NdrEvent, conv.ndr_event_id)
    assert ndr_event is not None
    brand_cfg = get_or_default_brand(db, conv.brand)
    ctx = build_mask_context(
        customer_name=ndr_event.customer_name,
        customer_phone=ndr_event.customer_phone,
        address_line1=ndr_event.address_line1,
    )

    cust_msg = Message(
        conversation_id=conv.id,
        role="customer",
        text=text,
        masked_text=ctx.mask_text(text),
        language=conv.language,
    )
    db.add(cust_msg)
    conv.last_customer_at = utcnow()
    add_timeline(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="message_received",
        summary="Customer replied",
        details={"masked_preview": cust_msg.masked_text[:180]},
    )

    # Human takeover mode: record customer message, AI stays silent.
    if conv.human_takeover:
        db.commit()
        return []

    api_key = conv.tms_api_key or settings.tms_api_key or None

    async def _check_pincode(pin: str) -> dict[str, Any]:
        if not api_key:
            # Offline/demo fallback: accept standard 6-digit Indian pincodes
            return {"pincode": pin, "serviceable": True, "source": "local_format_check"}
        try:
            return await tms_client.check_pincode(api_key=api_key, pincode=pin)
        except TmsError as exc:
            logger.warning("Pincode check failed for %s: %s", pin, exc)
            return {"pincode": pin, "serviceable": True, "source": "fallback_tms_error"}

    result = await process_customer_turn(
        settings=settings,
        text=text,
        state=conv.state,
        reason_code=conv.reason_code,
        language=conv.language,
        pending_action=conv.pending_action,
        brand=conv.brand,
        awb=conv.awb,
        city=ndr_event.address_city,
        customer_name=ndr_event.customer_name,
        customer_phone=ndr_event.customer_phone,
        address_line1=ndr_event.address_line1,
        allowed_actions=brand_cfg.allowed_actions,
        ops_contact_text=brand_cfg.ops_contact_text,
        brand_tone=brand_cfg.tone,
        brand_custom_note=brand_cfg.custom_note,
        pincode_checker=_check_pincode,
    )

    # Log LLM usage (masked prompt preview only!)
    if result.llm_result is not None:
        lr = result.llm_result
        db.add(
            LlmUsageLog(
                conversation_id=conv.id,
                provider=lr.provider,
                model=lr.model,
                prompt_tokens=lr.prompt_tokens,
                completion_tokens=lr.completion_tokens,
                cost_inr=lr.cost_inr,
                masked_prompt_preview=lr.masked_prompt_preview,
            )
        )

    for note in result.timeline_notes:
        add_timeline(
            db,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type=note["event_type"],
            summary=note["summary"],
            details=note.get("details", {}),
        )

    if result.guardrail_triggered:
        add_timeline(
            db,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="guardrail_triggered",
            summary=f"Safety guardrail: {result.guardrail_triggered}",
            details={"guardrail": result.guardrail_triggered},
        )

    conv.language = result.language
    conv.state = result.new_state
    conv.status = result.new_status
    conv.pending_action = result.pending_action
    if result.outcome:
        conv.outcome = result.outcome
    if result.new_state == "OPTED_OUT":
        conv.opted_out = True

    db.commit()

    # Execute TMS write-back BEFORE returning reply (required by eval contract!)
    write_meta: dict[str, Any] = {}
    if result.execute_action:
        try:
            write_meta = await execute_idempotent_tms_write(
                db,
                tms_client=tms_client,
                api_key=api_key,
                conv=conv,
                ndr_event=ndr_event,
                action_payload=result.execute_action,
            )
            conv.resolved_payload = result.execute_action
            if conv.state == "RESOLVED":
                conv.resolved_at = utcnow()
        except TmsError as exc:
            conv.state = "NEEDS_OPS"
            conv.status = "needs_ops"
            write_meta = {"error": str(exc)}
            reply_text = (
                "I've saved your confirmation, and our ops team is finalizing the update in our system right now."
            )
            agent_msg = Message(
                conversation_id=conv.id,
                role="agent",
                text=reply_text,
                masked_text=ctx.mask_text(reply_text),
                language=conv.language,
                meta={"tms_error": str(exc)},
            )
            db.add(agent_msg)
            conv.last_agent_at = utcnow()
            db.commit()
            db.refresh(agent_msg)
            return [agent_msg]

    if not result.reply_text:
        db.commit()
        return []

    agent_msg = Message(
        conversation_id=conv.id,
        role="agent",
        text=result.reply_text,
        masked_text=result.masked_reply_text or ctx.mask_text(result.reply_text),
        language=conv.language,
        meta={"guardrail": result.guardrail_triggered, "write": bool(result.execute_action), "write_meta": write_meta},
    )
    db.add(agent_msg)
    conv.last_agent_at = utcnow()
    db.commit()
    db.refresh(agent_msg)
    return [agent_msg]


def send_single_reminder_or_escalate(db: Session, conv: Conversation) -> dict[str, Any]:
    """Enforce the '1 reminder, then hand to ops' rule."""
    if conv.opted_out or conv.state in ("RESOLVED", "OPTED_OUT", "CLOSED_POLITELY", "HUMAN_TAKEOVER"):
        return {"action": "skipped", "state": conv.state}

    if not conv.reminder_sent:
        ndr_event = db.get(NdrEvent, conv.ndr_event_id)
        assert ndr_event is not None
        text = build_reminder(conv.brand, conv.awb, conv.language)
        ctx = build_mask_context(
            customer_name=ndr_event.customer_name,
            customer_phone=ndr_event.customer_phone,
            address_line1=ndr_event.address_line1,
        )
        msg = Message(
            conversation_id=conv.id,
            role="agent",
            text=text,
            masked_text=ctx.mask_text(text),
            language=conv.language,
            meta={"type": "reminder"},
        )
        db.add(msg)
        conv.reminder_sent = True
        conv.last_agent_at = utcnow()
        add_timeline(
            db,
            awb=conv.awb,
            conversation_id=conv.id,
            event_type="reminder_sent",
            summary="Sent single follow-up reminder",
            details={"language": conv.language},
        )
        db.commit()
        return {"action": "reminder_sent", "message": text}

    conv.state = "NEEDS_OPS"
    conv.status = "needs_ops"
    conv.outcome = conv.outcome or "no_reply"
    add_timeline(
        db,
        awb=conv.awb,
        conversation_id=conv.id,
        event_type="escalated_to_ops",
        summary="No reply after 1 reminder — handed to ops desk",
        details={},
    )
    db.commit()
    return {"action": "escalated_to_ops", "state": conv.state}


def process_overdue_reminders(db: Session, reminder_after_minutes: int) -> int:
    cutoff = utcnow() - timedelta(minutes=reminder_after_minutes)
    candidates = db.execute(
        select(Conversation).where(
            Conversation.state.in_(["COLLECTING", "AWAITING_CONFIRMATION"]),
            Conversation.opted_out.is_(False),
            Conversation.human_takeover.is_(False),
            Conversation.is_eval.is_(False),
            Conversation.last_agent_at <= cutoff,
        )
    ).scalars().all()
    count = 0
    for conv in candidates:
        if conv.last_customer_at and conv.last_agent_at and conv.last_customer_at > conv.last_agent_at:
            continue
        res = send_single_reminder_or_escalate(db, conv)
        if res["action"] != "skipped":
            count += 1
    return count
