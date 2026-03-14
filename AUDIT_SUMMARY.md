# Audit Summary — Newsletter Empire OS

Date: 2026-03-14

## Purpose
This report inventories the current repository, summarizes the runtime architecture, identifies security and operational constraints, and provides a high-level plan to install an automated agent fleet (50k-agent scale) later. No project files were modified by this audit.

## Repository Snapshot (top-level)
- [README.md](README.md)
- [index.html](index.html)
- [admin.html](admin.html)
- [app.py](app.py)
- [requirements.txt](requirements.txt)
- [assets/](assets/) (css/, js/)
- [scripts/](scripts/)
- [.gitignore](.gitignore)
- [.venv/] (local virtualenv — ignored normally)

Key assets in `assets/js`: `ai-core.js`, `marketing-agents.js`, `service-agents.js`, `dashboard.js`, `safe-dom.js`.

## High-level Architecture
- Backend: single-process Python Flask app in [app.py](app.py). Uses SQLAlchemy with `DATABASE_URL` (default: local SQLite `empire_customers.db`).
- Frontend: static `index.html` (storefront) and `admin.html` (dashboard) that call backend REST endpoints.
- Email Delivery: Resend API integration via `delivery_agent_send()` in [app.py](app.py).
- AI generation: Google Gemini integration (uses `google.generativeai` if `GEMINI_API_KEY` present). Failover logic in `execute_with_failover()` and `delegate_to_ai()`.
- Payment integration: Square client optional (uses environment tokens), webhook verification via HMAC in `/square-webhook`.
- Agent orchestration: lightweight in-memory `Agent Factory` (`/api/agent-factory/*`) which spins threads to run tasks and records audit entries to DB table `agent_audit`.
- Autonomous loop: `autonomous_assembly_line()` (Scout -> CCO -> Delivery) and heartbeat thread (`office_heartbeat`) when `operation_mode` is `AUTO`.
- Admin controls: endpoints guarded by `ADMIN_API_KEY` or JWT session cookie; operation mode toggle and diagnostics available (e.g., `api/admin/system-mode`, `api/admin/executive-audit`).

## Important Files & Purpose
- [app.py](app.py): The complete backend: endpoints, AI orchestration, delivery, DB bootstrap, agent audit, agent factory, and admin APIs.
- [admin.html](admin.html): Full dashboard UI; polls admin endpoints and includes Reactor/Agent Factory controls and manual switches.
- [index.html](index.html): Storefront and `start-trial` client flow.
- [assets/js/ai-core.js](assets/js/ai-core.js): Client-side agent simulation/orchestration for UI; expects real-time endpoints (SSE/polling).
- [scripts/](scripts): small utility scripts (test_coo.py, check_subscribers.py, send_direct_resend.py). Useful for smoke tests.

## Database Schema (created by `init_db()` in `app.py`)
- `subscribers(id, email UNIQUE, plan, payment_id, join_date)`
- `internal_comms(id, timestamp, sender, message)` — used as a structured event log
- `settings(key, value)` — runtime flags and persisted reports
- `agent_audit(id, timestamp, agent, task, source, output, compliance, reason)` — verifiable agent action ledger

## Runtime Environment / Required Environment Variables
- `DATABASE_URL` (defaults to sqlite:///empire_customers.db)
- `ADMIN_API_KEY` (required for admin endpoints — app fails closed without it)
- `RESEND_API_KEY` (optional, required for live email delivery)
- `SENDER_EMAIL` / `RESEND_FROM_EMAIL` (recommended verified sender)
- `GEMINI_API_KEY` (optional — enables Gemini AI generation)
- `OPENAI_API_KEY` / `GROK_API_KEY` (present but Gemini is preferred)
- `SQUARE_ACCESS_TOKEN`, `SQUARE_WEBHOOK_SECRET`, `SQUARE_LOCATION_ID` (optional, for payments)
- `ALLOW_KEYLESS_TEST`, `SIMULATE_DELIVERY` (testing flags)

## Security Observations
- Secrets are read from environment variables (good). `.gitignore` appears present.
- Admin endpoints are fail-closed when `ADMIN_API_KEY` is not set (explicit protection). JWT login uses `JWT_SECRET` from env.
- `/square-webhook` verifies signature using HMAC; good practice.
- `delivery_agent_send()` sanitizes content by default (HTML escaping); your recent surgical patch bypasses that for `start-trial` when posting raw HTML directly to Resend.
- The `issue_order_test` endpoint is keyless only when `ALLOW_KEYLESS_TEST=1` — ensure this is disabled in production.

## Operational Limits & Missing Pieces for 50k-Scale Agents
Current repo provides a functional prototype and in-memory agent factory. To run 50k AI agents you will need substantial additional infrastructure:
- Persistent worker orchestration (Celery/RQ/Kubernetes Jobs) rather than in-memory threads.
- Distributed task queue (Redis/RabbitMQ/GCP PubSub) to schedule and scale agent tasks.
- Horizontal autoscaling and worker pools per agent class (stateless workers that call Gemini/OpenAI).
- Rate-limiting and API key sharding for provider quotas (Gemini/OpenAI charge and request limits).
- Cost and quota forecasting (50k agents * concurrency * prompts => significant spend). Build a token-usage ledger and caps per agent.
- Persistent agent state store (Redis + DB) rather than in-memory dict `_active_agents`.
- Robust retry/backoff, dead-letter queues, and circuit breakers for provider outages.
- Compliance / anti-spam: explicit opt-in & unsubscribe flows, per-recipient throttling, suppression lists, and bounce handling.

## Suggested System Layout for 50k-Agent Fleet (High Level)
1. API & Control Layer
   - Keep `app.py` or convert to a small control API (no heavy tasks). Provide endpoints: `POST /agent/fleet/deploy`, `POST /agent/fleet/scale`, `GET /agent/metrics`.
2. Orchestration Layer
   - Use Kubernetes + Horizontal Pod Autoscaler to run worker pools.
   - Workers pull tasks from Redis/RabbitMQ (Celery or custom worker). Each task is a single agent action (scout, draft, send email).
3. Storage & Ledger
   - PostgreSQL for subscriber & audit tables, Redis for ephemeral state and rate-limiting.
   - Token-usage ledger table for billing and throttling.
4. Provider Access
   - Pool API keys (if allowed by provider) or use a single enterprise account. Implement per-worker request quotas.
5. Delivery
   - Use provider like Resend, Postmark, or an ESP with high throughput. Respect sending limits and domain verification.
6. Control UI
   - `admin.html` already contains manual switches: extend to show fleet capacity, allow `operation_mode` manual override, and provide a `kill-switch` UI.

## Manual Switch / Kill Switch
- Repo already exposes `api/admin/system-mode` and uses `operation_mode` setting. It also uses `autopilot_active` and a heartbeat. For a production kill-switch:
  - Persist `engine_state` / `operation_mode` in `settings` table (already present via `get_setting()`/`save_setting()`).
  - Gate all worker task dispatchers to check `operation_mode != 'AUTO'` or `engine_state == 'OFFLINE'` before running resource-heavy tasks.
  - Build a high-priority `/api/admin/engine/toggle` endpoint and wire dashboard controls.

## Shortcomings & Risks
- Running raw HTML emails (as in your surgical patch) bypasses template sanitization — ensure strict content policy for AI outputs to avoid malicious links or JS.
- The `delivery_agent_send()` currently escapes content by default; any bypass needs careful sanitization and CSP/relays via ESPs.
- In-memory `_active_agents` will not survive restarts; do not rely on it for production orchestration.
- No rate-limiting or batching for large-scale sends; sending to many recipients will trigger provider limits and risk account suspension.

## Next Steps (recommended, non-destructive)
1. Set up a staging environment with `DATABASE_URL` pointing to Postgres and set `SIMULATE_DELIVERY=1` for tests.
2. Provide `RESEND_API_KEY` and `GEMINI_API_KEY` in staging to run end‑to‑end tests (small scale, e.g., 10 agents).
3. Implement a prototype worker using Celery + Redis that consumes tasks from `/api/agent-factory/create` and writes to `agent_audit`.
4. Add a persistent `engine_state` key in `settings` and gate `autonomous_assembly_line()` and task dispatchers to check it.
5. Run a controlled email deliverability test (verified sender domain) and confirm inbox rendering.

## Files of Interest (quick links)
- Control & runtime: [app.py](app.py)
- Dashboard: [admin.html](admin.html)
- Storefront: [index.html](index.html)
- Client-side orchestration: [assets/js/ai-core.js](assets/js/ai-core.js)
- Delivery utilities: [scripts/send_direct_resend.py](scripts/send_direct_resend.py)

---

If you want, I can now generate a non-destructive plan and a minimal prototype for running a small worker fleet (Celery + Redis) and wire the persistent kill-switch. Do you want that next?