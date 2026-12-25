# Dellivery NDR Rescue — Architecture

This document covers the system diagram, PostgreSQL data model, key request flows, and engineering trade-offs for the 5-day pilot.

---

## 1. High-Level System Diagram

```mermaid
flowchart LR
  TMS["Dellivery TMS Sandbox<br/>(30 rpm, 5xx, paginated)"] -->|"Paginated Poll +<br/>Webhook (dedupe ndr_id)"| API["FastAPI Backend<br/>(Render)"]
  Vercel["React + Vite UI<br/>(Vercel)<br/>/ops · /chat · /brands"] -->|"/api/* proxy & CORS"| API
  Eval["Automated Evaluator<br/>POST /api/eval/*"] -->|"ENABLE_EVAL_API=true"| API

  API <--> DB[("Neon PostgreSQL<br/>7 tables")]
  API --> Agent["Hybrid Agent Pipeline<br/>(agent.py + dates.py + pii.py)"]
  Agent -->|"PII-masked JSON prompt"| LLM["Groq (qwen/qwen3.8-27b)<br/>+ 429 Fallback Model<br/>+ Rules Fallback"]
  Agent -->|"Deterministic Idempotency-Key<br/>26 rpm limiter + jittered backoff"| TMS
```

### Component Responsibilities

| Layer | Files | Responsibility |
|---|---|---|
| **Ingestion** | `backend/app/services/poller.py`, `backend/app/routers/webhooks.py` | Receives NDRs via webhook and paginated polling (`GET /v1/ndr?status=open&per_page=50`), deduplicated on `ndr_id`. Manual `Sync TMS` auto-advances pages incrementally. |
| **TMS Client** | `backend/app/services/tms_client.py` | Shared async `httpx` client with per-`api_key` sliding-window rate limiter (26 rpm guard below 30 rpm limit), `429 Retry-After`, jittered exponential backoff on `5xx`/timeouts, fail-fast on `4xx`, and deterministic `Idempotency-Key` headers. |
| **Safety & Dates** | `backend/app/services/pii.py`, `backend/app/services/dates.py` | Reversible PII masking (`[NAME_1]`, `[PHONE_1]`, `[ADDR_1]`, `[EMAIL_1]`) while keeping 6-digit pincodes intact; 3-layer no-promise filter; IST (`UTC+5:30`) date math (today to +3 days, no Sundays; parses relative words, weekday names, and explicit calendar dates). |
| **AI Agent** | `backend/app/services/agent.py`, `backend/app/services/llm.py` | Stateful multilingual orchestrator (EN, Hinglish, Hindi Devanagari, Tamil script) with pre-LLM safety shortcuts (`STOP`, abuse, discount, off-topic), multi-turn address + pincode + landmark collection, mandatory confirm-back, and Groq JSON extraction with `429` failover + deterministic `rules` fallback. |
| **Write-Back & Audit** | `backend/app/services/orchestrator.py` | Persists `idempotent_writes` *before* calling TMS, executes writes synchronously before responding to `/api/eval/*`, redacts street addresses (`line1`) in timeline logs, appends `timeline_events`, enforces max 1 reminder, and pauses AI on `human_takeover`. |
| **Frontend** | `frontend/src/pages/OpsConsole.tsx`, `CustomerChat.tsx`, `BrandConfigPage.tsx` | Ops Console (KPIs, breakdowns, filters, timeline, Masked PII toggle, takeover), WhatsApp-style demo simulator (synced existing users + personas + guided test panel), and per-brand policy editor. |

---

## 2. Data Model (PostgreSQL — SQLAlchemy 2.0)

```mermaid
erDiagram
  NDR_EVENTS ||--o{ CONVERSATIONS : "starts"
  CONVERSATIONS ||--o{ MESSAGES : "contains"
  CONVERSATIONS ||--o{ TIMELINE_EVENTS : "logs"
  CONVERSATIONS ||--o{ LLM_USAGE_LOGS : "tracks"
  CONVERSATIONS ||--o{ IDEMPOTENT_WRITES : "guards"

  BRAND_CONFIGS {
    string id PK
    string brand_name UK
    string tone
    json allowed_actions
    json allowed_languages
    string ops_contact_text
    text custom_note
  }

  NDR_EVENTS {
    string id PK
    string ndr_id UK
    string awb
    string brand
    string reason_code
    int attempt_no
    int cod_amount
    string customer_name "PII - local DB only"
    string customer_phone "PII - local DB only"
    text address_line1 "PII - local DB only"
    string address_city
    string address_pincode
    string source "poller|webhook|eval|demo"
  }

  CONVERSATIONS {
    string id PK
    string ndr_event_id FK
    string awb
    string brand
    string language
    string state "COLLECTING|AWAITING_CONFIRMATION|RESOLVED|OPTED_OUT|CLOSED_POLITELY|NEEDS_OPS|HUMAN_TAKEOVER"
    string outcome
    json pending_action
    json resolved_payload
    bool reminder_sent
    bool opted_out
    bool human_takeover
    string tms_api_key "per-conversation eval key"
  }

  MESSAGES {
    string id PK
    string conversation_id FK
    string role "agent|customer|human_ops"
    text text
    text masked_text "PII-redacted audit copy"
    string language
    json meta
  }

  TIMELINE_EVENTS {
    string id PK
    string awb
    string conversation_id FK
    string event_type
    text summary
    json details "line1 redacted"
    datetime created_at
  }

  IDEMPOTENT_WRITES {
    string id PK
    string idempotency_key UK "SHA-256 deterministic"
    string awb
    string conversation_id
    string action
    json payload
    string status "pending|succeeded|failed"
    int attempts
    json response_json
  }

  LLM_USAGE_LOGS {
    string id PK
    string conversation_id
    string provider
    string model
    int prompt_tokens
    int completion_tokens
    float cost_inr
    text masked_prompt_preview "no raw PII"
  }
```

### Key Schema Invariants
- **`ndr_events.ndr_id` (`UNIQUE`)** guarantees duplicate deliveries across polling and webhooks never contact a customer twice.
- **`idempotent_writes.idempotency_key` (`UNIQUE`)** is committed with `status = 'pending'` **before** any outbound TMS write, guaranteeing retries after lost HTTP responses reuse the exact same key.
- **PII isolation:** Raw `customer_name`, `customer_phone`, and `address_line1` live only in `ndr_events` (and customer-facing `messages.text`). `llm_usage_logs.masked_prompt_preview` and `timeline_events.details` never store raw PII.
- **Multi-tenant eval isolation:** `conversations.tms_api_key` binds each eval session to the caller's own TMS sandbox key.

---

## 3. Idempotent Write-Back Sequence (Dropped Response Safety)

```mermaid
sequenceDiagram
  participant C as Customer / Eval
  participant O as Orchestrator
  participant DB as PostgreSQL
  participant T as Legacy TMS

  C->>O: "Yes, correct"
  O->>O: Compute SHA-256 Idempotency-Key
  O->>DB: Insert idempotent_writes (status=pending) & COMMIT
  O->>T: POST /v1/shipments/{awb}/reattempt + Idempotency-Key
  T--xO: Commits write, drops response (timeout / 500)
  O->>T: Retry w/ EXACT SAME Idempotency-Key (backoff + jitter)
  T-->>O: 200 OK (deduplicated — no double reschedule)
  O->>DB: Update status=succeeded + append timeline_events
  O-->>C: Return confirmation reply synchronously
```

---

## 4. Key Engineering Trade-Offs

| Decision | Pilot Choice | Rationale | Production Upgrade |
|---|---|---|---|
| **Ingestion** | Poll + Webhook | Webhooks drop events occasionally; polling is the reliable source of truth while webhooks lower latency. | Dedicated queue + HMAC webhook signature verification |
| **Agent Design** | Hybrid rules + LLM | Deterministic Python guarantees `STOP`, zero discount promises, IST/Sunday rules, and pincode checks while LLM handles messy natural language. | Continuous fine-tuning/prompt eval on real transcripts |
| **Rate Limiter** | In-memory per-key sliding window | Clean and zero-dependency for single-instance pilot (26 rpm < 30 rpm cap). | Redis-backed distributed limiter across replicas |
| **LLM Resilience** | Groq primary + env fallback model + rules | Stays well under ₹10/rescue (~₹0.04–₹0.06/rescue) and avoids `500`s during free-tier `429` bursts. | Paid SLA tier + multi-vendor failover |
| **Schema Management** | `Base.metadata.create_all()` | Fast iteration for 5-day pilot across Neon Postgres and SQLite test DBs. | Alembic versioned migrations |
| **Channel** | WhatsApp-style web chat | Avoids Meta Business template approval delay during pilot while proving full UX. | WhatsApp Business Cloud API adapter |
| **Auth** | Open pilot UI + env-gated `/api/eval/*` | Brief didn't require login; automated grader must call `/api/eval/*` directly with `tms_api_key`. | SSO + RBAC (`ops_agent`, `ops_lead`, `admin`) + actor audit IDs |
| **Background Poller** | `ENABLE_POLLER=false` on Render | Prevents draining the 30 rpm TMS sandbox quota during grading; manual `Sync TMS` pulls pages on demand. | Separate always-on worker for `<30m` SLA & timed 1-hr reminders |
| **Single Live URL Proxy** | Vercel `/api/*` rewrite to Render | Both the React UI and automated `/api/eval/*` hooks work under the single submitted Vercel URL. | API Gateway / custom domain routing |
