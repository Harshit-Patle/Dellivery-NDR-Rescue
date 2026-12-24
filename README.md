# Dellivery NDR Rescue

End-to-end AI agent system that saves failed Cash-on-Delivery (COD) shipments across **English, Hinglish, Hindi (Devanagari), and Tamil** on a WhatsApp-style interface, safely writes outcomes back to Dellivery's flaky legacy TMS with deterministic idempotency, and gives ops teams a live console with human takeover and cost tracking.

**Stack:** React.js (Vite + TypeScript) · FastAPI (Python 3.12+) · PostgreSQL (Neon) · Groq (`qwen/qwen3.8-27b` with automatic `openai/gpt-oss-20b` 429 failover + deterministic multilingual fallback)

## Live Deployment

- **Frontend (Vercel):** https://dellivery-ndr-pi.vercel.app/
- **Backend API (Render):** https://dellivery-ndr-backend-rryr.onrender.com
- **Health Check:** https://dellivery-ndr-backend-rryr.onrender.com/health
- **API Docs (Swagger):** https://dellivery-ndr-backend-rryr.onrender.com/docs

---

## Verification & Eval Results

| Check | Result |
|---|---|
| **Automated Test Suite (`pytest -v`)** | **14 / 14 passed** (retries, `429 Retry-After`, pagination, dropped-response idempotency, PII masking, IST Sunday skipping, brand config enforcement, Tamil script, zero write-backs on discount/abuse, Groq `429` failover) |
| **300-Conversation Eval (offline `rules` mode)** | **300 / 300 (100.0%)** — `en` 94/94 · `hi` 69/69 · `hinglish` 88/88 · `ta` 49/49 · **11/11** bad pincode rejections |
| **Safety Audit (all 300 conversations)** | **0 PII leaks · 0 promise violations · 0 post-`STOP` messages** |
| **Live Groq Smoke Test (`--limit 3 --delay 1`)** | **3 / 3 (100.0%)** — est. **₹0.0085** per rescued shipment *(well below ₹10 cap)* |
| **Live TMS Sandbox E2E (`/api/eval/*`)** | `DLVSBBF2574C` → **`REATTEMPT_SCHEDULED`** (2 timeline events, zero duplicates) |

> **Note:** On Render free tier, instances sleep after inactivity (~30–50s cold start). Hit `/health` once before demoing. Use **Sync TMS** (instead of local-only **Seed 25 Pilot NDRs**) in production.

---

## Architecture

```mermaid
flowchart LR
  TMS["Legacy TMS Sandbox<br/>(30 rpm, 5xx, paginated)"] -->|"Poll + Webhook"| Poller["Poller / Webhook<br/>(dedupe by ndr_id)"]
  Poller --> DB[("PostgreSQL<br/>NDRs, Convs, Timeline,<br/>Idempotent Writes, PII")]
  Customer["Customer<br/>(WhatsApp-style Web Chat)"] <--> API["FastAPI Backend<br/>& Eval Hooks"]
  API <--> Agent["Multilingual Agent<br/>(EN / Hinglish / HI / TA)<br/>+ Safety Guardrails"]
  Agent <--> PII["PII Masker<br/>([NAME_1], [PHONE_1], [ADDR_1])"]
  PII <--> LLM["LLM Provider<br/>(Gemini / OpenAI / Rules)"]
  Agent -->|"Idempotency-Key +<br/>Retries + Rate Limit"| TMS
  API <--> Ops["React Ops Console<br/>(Filters, Timeline, Takeover,<br/>Brand Config, Metrics)"]
```

---

## Requirements Coverage

| Req | Status | Implementation |
|---|---|---|
| **M1** Discovery note (≤ 2 pages) | ✅ | [docs/discovery.md](docs/discovery.md) |
| **M2** Resilient TMS client | ✅ | `backend/app/services/tms_client.py` (per-key sliding window rate limit, exponential backoff + jitter on `5xx`/timeouts, `429 Retry-After`, pagination, deterministic `Idempotency-Key`) |
| **M3** Multilingual agent | ✅ | `backend/app/services/agent.py` (5 NDR openers, EN/Hinglish/HI/TA, structured slot/date/address/prepaid/RTO collection, IST Sunday-skipping date validation, confirm-back, 1 reminder → ops, polite close on abuse) |
| **M4** Write-back & timeline | ✅ | `backend/app/services/orchestrator.py` (persisted `idempotent_writes` table + append-only `timeline_events`) |
| **M5** Ops console | ✅ | `frontend/src/pages/OpsConsole.tsx` (KPIs, filters, live transcript, PII-masked toggle, timeline, human takeover/release, manual reply) |
| **M6** Safety | ✅ | `backend/app/services/pii.py` (reversible masking before LLM & logs, no-promise output filter, `STOP` opt-out + post-STOP silence) |
| **G1** Eval harness | ✅ | `backend/eval/run_eval.py` (300 sample conversations, accuracy by action & language, pincode rejection rate, safety audit, ₹/rescued shipment) |
| **G2** Brand config | ✅ | `backend/app/routers/brands.py` + `frontend/src/pages/BrandConfigPage.tsx` (`tone`, `allowed_actions`, `allowed_languages`, and `custom_note` passed into the agent & prompt) |
| **Bonus** Pincode check & Hindi/Tamil script | ✅ | Live `GET /v1/pincodes/{pincode}` serviceability check + Devanagari & Tamil replies |

---

## Automated Evaluation Hooks

Enabled when `ENABLE_EVAL_API=true` (returns `404` when disabled):

1. `POST /api/eval/conversations`  
   Body: `{"awb": "...", "tms_api_key": "..."}`  
   Returns: `{"conversation_id": "...", "messages": [{"text": "..."}]}`
2. `POST /api/eval/conversations/{id}/messages`  
   Body: `{"text": "..."}`  
   Returns: `{"messages": [{"text": "..."}]}` (synchronously after completing any TMS write-back)

---

## Quick Start (Local)

### 1. Database (PostgreSQL)
Use a cloud PostgreSQL database (e.g., [Neon](https://neon.tech) or [Supabase](https://supabase.com)) and set `DATABASE_URL` in `backend/.env` with the **`postgresql+psycopg://`** scheme:
```env
DATABASE_URL=postgresql+psycopg://<user>:<password>@<host>/<db>?sslmode=require
```

*(For quick offline local dev, `sqlite:///./dellivery_dev.db` also works.)*

### 2. Backend (FastAPI)
```bash
cd backend
cp .env.example .env
# Optional: set TMS_API_KEY, GEMINI_API_KEY or OPENAI_API_KEY (defaults to offline rules engine if blank)
python -m venv .venv
.\.venv\Scripts\activate   # On macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### 3. Frontend (React + Vite)
```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`:
- **Ops Console:** click **Seed 25 Pilot NDRs** to populate sample data immediately.
- **WhatsApp Chat Demo:** start a live chat in EN/Hinglish/Hindi/Tamil with one-click edge-case chips (`STOP`, bad pincode `41102`, discount ask, abusive message, off-topic).
- **Brand Config:** customize tone, allowed actions, and languages per brand.

### 4. Run Tests & 300-Conversation Eval Harness
```bash
cd backend
pytest -v
python eval/run_eval.py --provider rules   # full 300-case offline benchmark
python eval/run_eval.py --limit 3 --delay 1  # live LLM smoke check
```

---

## Deployment Checklist
1. Push repository to a **public GitHub repo** (without `.env`).
2. Provision **PostgreSQL** (Neon / Supabase / Render / Railway).
3. Deploy `backend/` with env vars:
   - `DATABASE_URL=postgresql+psycopg://...`
   - `ENABLE_EVAL_API=true`
   - `ENABLE_POLLER=true` (optional; webhook + poller share `ndr_id` dedupe)
   - `TMS_BASE_URL=https://d2fx6o52qv8n2b.cloudfront.net`
   - `TMS_API_KEY=<your-sandbox-key>`
   - `GEMINI_API_KEY=<key>` or `OPENAI_API_KEY=<key>` (`LLM_PROVIDER=auto`)
   - `CORS_ORIGINS=https://<your-frontend-domain>`
4. Deploy `frontend/` (Vercel / Netlify) with `VITE_API_BASE_URL=https://<your-backend-domain>`.
5. Verify `/health` and run a smoke test against `POST /api/eval/conversations` with a live sandbox AWB.

---

## Create a Live TMS Sandbox Key
```bash
curl -X POST https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants \
  -H "Content-Type: application/json" \
  -d '{"name":"dellivery-pilot-fde"}'
```
