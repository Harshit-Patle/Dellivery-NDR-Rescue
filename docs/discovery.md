# Dellivery NDR Rescue — Discovery & Scoping Note

**Prepared by:** Forward Deployed Engineer  
**Stakeholders:** Ritu Malhotra (Head of Last-Mile Ops), Karan (TMS Engineering), Fatima (NDR Desk Lead)  
**Pilot Duration:** 5-day build → 4-week pilot across 10 D2C brands

---

## 1. Users & Today's Process

| User | Role & Pain Today |
|---|---|
| **End Customer (COD buyer)** | Receives missed-attempt call/SMS too late; speaks English, Hinglish, Hindi (Devanagari), or Tamil. Frustrated by repeat blind attempts or unreachable desks. |
| **NDR Desk Agent (40 staff, Gurugram)** | Works manually off spreadsheets after the courier already marked RTO. Reaches only ~35% of failed COD orders; spends time on repetitive slot/address collection and angry calls. |
| **Ops Lead / Head (Ritu / Fatima)** | Lacks real-time visibility into rescue rate, root causes, and cost per saved shipment. Absorbs brand chargebacks when agents make unauthorized discount promises or double-book couriers. |
| **Courier Partner** | Penalized for duplicate/conflicting re-attempts and incomplete addresses lacking house number, landmark, or serviceable pincode. |
| **D2C Brand** | Pays ₹150–₹200 two-way freight per RTO; threatens to churn when RTO exceeds ~30%. |

**Today's workflow:**  
First COD attempt fails (~18% of orders) → courier logs NDR into legacy TMS → ops exports spreadsheet → manual calling reaches ~35%, often after RTO cutoff → manual TMS update (error-prone, occasional duplicate reschedules).

---

## 2. Success Metrics (4-Week Pilot Targets)

| Metric | Baseline | Target | Why It Matters |
|---|---|---|---|
| **RTO Rate (pilot brands)** | 31% | **< 24%** | Direct freight savings (₹150–₹200/shipment) and brand retention |
| **Re-attempt Success Rate** | Manual baseline | **> 70%** | Confirms captured slots/addresses are genuinely deliverable |
| **Median Time to Resolve** | Hours / post-RTO | **< 2 hours** (first outreach < 30 min) | Reaches buyer before courier locks RTO |
| **Contact Rate** | ~35% | **> 75%** | Async WhatsApp-style chat outperforms cold calls |
| **Duplicate TMS Writes** | Non-zero (vendor retries) | **0** | Eliminates courier penalties via `Idempotency-Key` |
| **Cost per Rescued Shipment** | Manual ops payroll | **< ₹10** | Finance viability gate (LLM tokens + messaging) |
| **Safety Violations** | Ad-hoc (10% discount incidents) | **0** | Zero unauthorized promises, zero post-`STOP` sends, zero PII leaks to LLM logs |

---

## 3. Pilot Scope vs. Non-Scope

### In Scope (5-Day Build)
- **Resilient TMS integration:** Paginated polling + webhook ingestion, 30 req/min rate limiting, retry with exponential backoff on `5xx`/`429`, deterministic `Idempotency-Key` on all writes.
- **Multilingual AI Agent:** English, Hinglish, Hindi (Devanagari), and Tamil; tailored openers for all 5 NDR reason codes (`CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `CUSTOMER_REFUSED`, `COD_NOT_READY`).
- **Structured Outcomes & Guardrails:** Re-attempt (today to +3 days IST, no Sundays, morning/afternoon/evening), address update with **6-digit + TMS serviceability pincode check**, switch COD → prepaid (payment link handled by TMS), confirmed RTO, single reminder on no-reply then hand to ops, polite close on abuse, redirect on off-topic, strict `STOP` opt-out.
- **Safety & Privacy:** Reversible PII masking before every LLM call and log write; output filter blocking refund/discount/free-delivery promises.
- **Ops Console & WhatsApp-Style Chat:** Live filterable list, shipment timeline, human takeover/release, KPIs + ₹/rescued shipment, per-brand config (tone, allowed actions, languages).
- **Eval Harness:** Automated benchmark on all 300 sample conversations plus required `/api/eval/*` hooks.

### Explicitly Out of Scope (Post-Pilot)
- Production WhatsApp Business API / Meta template approval & billing setup (web chat simulator stands in during pilot).
- Payment gateway orchestration (TMS owns prepaid payment link generation).
- Automated outbound voice calls / IVR (listed as bonus/phase 2).
- Fraud scoring, fake-attempt courier audits, or automated refund/discount negotiation.
- Multi-region RBAC/SSO and full warehouse ERP sync.

---

## 4. Key Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| **Lost HTTP response after TMS write succeeds** | Double reschedule → courier penalty | Deterministic `Idempotency-Key` persisted before sending; never generate a new key on retry. |
| **Dropped webhooks & TMS 5xx / 429 spikes** | Missed NDRs or throttled writes | Poll paginated feed continuously as source of truth; per-key token bucket (< 30 rpm) + `Retry-After` + jittered backoff. |
| **PII sent to third-party LLM / logs** | Legal/compliance breach | Pre-prompt masking (`[PHONE_1]`, `[ADDR_1]`, `[NAME_1]`) stored only in local Postgres; automated tests verify raw phones/addresses never reach LLM or logs. |
| **Hallucinated dates (Sundays / >3 days) or bad pincodes** | Rejected TMS writes / broken promises | IST date math and 6-digit + `GET /v1/pincodes/{pin}` validation run in deterministic code, never delegated solely to LLM. |
| **Unauthorized discounts/refunds** | Brand chargebacks | Strict system prompt + deterministic output policy filter before every message leaves the system. |
| **Over-messaging / abusive loops** | Customer churn & legal risk | Hard cap of 1 reminder before ops escalation; immediate `opt-out` API call on `STOP`; immediate polite close on abuse. |
| **Silent language mismatch** | Low resolution in TN/UP/Bihar | Detect customer reply language/script dynamically (don't blindly trust `preferred_language` when null or switched). |
