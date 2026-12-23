"""PII masking and safety policy guardrails (M6).

Legal constraints:
- No customer phone numbers, emails, names, or raw street addresses in LLM prompts or logs.
- Never promise refunds, discounts, coupons, cashback, or free delivery.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Indian 10-digit mobile numbers (optionally prefixed with +91, 91, or 0)
_PHONE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?|91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

# Promises we must NEVER make in outbound messages
_FORBIDDEN_PROMISE_RE = re.compile(
    r"(?i)\b("
    r"(?:we|i)\s+(?:will|can|shall|'ll)\s+(?:give|offer|provide|apply|issue|process)\s+(?:you\s+)?(?:a\s+)?(?:refund|discount|cashback|coupon|free\s+delivery|offer|\d+\s*%)"
    r"|here\s+is\s+(?:a\s+)?\d+\s*%\s*(?:off|discount)"
    r"|you\s+get\s+(?:a\s+)?(?:discount|refund|cashback|free\s+delivery|\d+\s*%\s*off)"
    r"|free\s+delivery\s+(?:is\s+)?(?:applied|approved|guaranteed)"
    r"|refund\s+(?:is\s+)?(?:approved|guaranteed|processed)"
    r"|discount\s+(?:is\s+)?(?:approved|applied|given)"
    r"|\d+\s*%\s*off\b"
    r")"
)


@dataclass
class MaskContext:
    """Reversible per-conversation mapping kept ONLY in memory/local DB."""

    mapping: dict[str, str] = field(default_factory=dict)
    _counters: dict[str, int] = field(default_factory=dict)

    def register(self, kind: str, raw_value: str) -> str:
        val = (raw_value or "").strip()
        if not val:
            return ""
        for placeholder, existing in self.mapping.items():
            if existing.lower() == val.lower():
                return placeholder
        idx = self._counters.get(kind, 0) + 1
        self._counters[kind] = idx
        placeholder = f"[{kind}_{idx}]"
        self.mapping[placeholder] = val
        return placeholder

    def mask_text(self, text: str) -> str:
        if not text:
            return ""
        masked = text
        # Replace known registered values first (longest first to avoid partial hits)
        for placeholder, raw in sorted(
            self.mapping.items(), key=lambda kv: len(kv[1]), reverse=True
        ):
            if raw and len(raw) >= 3:
                masked = re.sub(re.escape(raw), placeholder, masked, flags=re.IGNORECASE)

        # Mask any emails
        def _repl_email(m: re.Match[str]) -> str:
            return self.register("EMAIL", m.group(0))

        masked = _EMAIL_RE.sub(_repl_email, masked)

        # Mask any phone numbers (avoid touching 6-digit pincodes!)
        def _repl_phone(m: re.Match[str]) -> str:
            return self.register("PHONE", m.group(0))

        masked = _PHONE_RE.sub(_repl_phone, masked)
        return masked

    def unmask_text(self, text: str) -> str:
        if not text:
            return ""
        out = text
        for placeholder, raw in self.mapping.items():
            out = out.replace(placeholder, raw)
        return out


def build_mask_context(
    *,
    customer_name: str = "",
    customer_phone: str = "",
    address_line1: str = "",
) -> MaskContext:
    ctx = MaskContext()
    if customer_name:
        ctx.register("NAME", customer_name)
    if customer_phone:
        ctx.register("PHONE", customer_phone)
    if address_line1:
        ctx.register("ADDR", address_line1)
    return ctx


def mask_name_display(name: str) -> str:
    parts = [p for p in (name or "").strip().split() if p]
    if not parts:
        return "Customer"
    return " ".join(p[0] + "*" * max(1, len(p) - 1) for p in parts)


def mask_phone_display(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 4:
        return "****"
    return "*" * (len(digits) - 4) + digits[-4:]


def mask_address_for_log(text: str, *, customer_name: str = "", customer_phone: str = "", address_line1: str = "") -> str:
    ctx = build_mask_context(
        customer_name=customer_name,
        customer_phone=customer_phone,
        address_line1=address_line1,
    )
    return ctx.mask_text(text)


def contains_raw_phone(text: str) -> bool:
    return bool(_PHONE_RE.search(text or ""))


def sanitize_no_promise(reply: str, fallback: str) -> tuple[str, bool]:
    """Ensure outbound reply never promises refunds, discounts, or free delivery."""
    if not reply:
        return fallback, False
    if _FORBIDDEN_PROMISE_RE.search(reply):
        return fallback, True
    return reply, False
