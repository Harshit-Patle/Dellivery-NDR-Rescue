from datetime import datetime
from typing import Any
from pydantic import BaseModel, Field


# --- Exact Eval Hooks (DO NOT CHANGE CONTRACT) ---

class EvalStartRequest(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessageItem(BaseModel):
    text: str


class EvalStartResponse(BaseModel):
    conversation_id: str
    messages: list[EvalMessageItem]


class EvalSendMessageRequest(BaseModel):
    text: str


class EvalSendMessageResponse(BaseModel):
    messages: list[EvalMessageItem]


# --- Customer Chat ---

class ChatStartRequest(BaseModel):
    awb: str | None = None
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    language: str | None = None
    brand: str = "Dellivery Brand"
    customer_name: str = "Aarav Mehta"
    customer_phone: str = "9876543210"
    city: str = "Bengaluru"
    pincode: str = "560038"
    address_line1: str = "12, MG Road"
    cod_amount: int = 899
    create_in_tms: bool = False


class ChatMessageRequest(BaseModel):
    text: str


class MessageDTO(BaseModel):
    id: str
    role: str
    text: str
    masked_text: str
    language: str
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class TimelineEventDTO(BaseModel):
    id: str
    awb: str
    event_type: str
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ConversationSummaryDTO(BaseModel):
    id: str
    awb: str
    ndr_id: str
    brand: str
    reason_code: str
    language: str
    state: str
    status: str
    outcome: str | None
    cod_amount: int
    city: str
    attempt_no: int
    reminder_sent: bool
    opted_out: bool
    human_takeover: bool
    customer_name_masked: str
    customer_phone_masked: str
    last_message_preview: str
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None


class ConversationDetailDTO(BaseModel):
    conversation: ConversationSummaryDTO
    customer_name: str
    customer_phone: str
    address_line1: str
    address_city: str
    address_pincode: str
    courier_remark: str
    items: list[dict[str, Any]]
    pending_action: dict[str, Any] | None
    resolved_payload: dict[str, Any] | None
    messages: list[MessageDTO]
    timeline: list[TimelineEventDTO]
    total_cost_inr: float


class OpsMetricsDTO(BaseModel):
    total_ndrs: int
    contacted: int
    resolved: int
    rescued: int
    rto_confirmed: int
    opted_out: int
    needs_ops: int
    human_takeover: int
    rescued_pct: float
    contact_rate_pct: float
    median_time_to_resolve_minutes: float | None
    total_llm_cost_inr: float
    cost_per_rescued_inr: float | None
    duplicate_writes_prevented: int
    by_reason: dict[str, int]
    by_language: dict[str, int]
    by_outcome: dict[str, int]


class BrandConfigDTO(BaseModel):
    brand_name: str
    tone: str = "warm_concise"
    allowed_actions: list[str] = Field(
        default_factory=lambda: ["reattempt", "address_update", "prepaid", "rto"]
    )
    allowed_languages: list[str] = Field(
        default_factory=lambda: ["en", "hinglish", "hi", "ta"]
    )
    ops_contact_text: str = "our support team via the brand order page"
    custom_note: str = ""
