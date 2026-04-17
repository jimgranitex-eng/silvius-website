# Delivery System Review

_Last updated: 2026-04-05_

## Executive summary

The delivery system is centered in `app.py` and uses a **portal-link email model**:

1. a subscriber is created or selected,
2. a newsletter issue is chosen from `content_reservoir`,
3. an unlock email is built,
4. `delivery_agent_send()` dispatches via **Resend** or falls back to **simulation** when explicitly allowed,
5. every attempt is recorded in `delivery_logs`, and
6. the reader opens `/api/unlock-edition` to view the issue and archive.

I also cleaned up the connected delivery pieces so the current system is easier to audit:

- unified simulation handling across `ALLOW_SIMULATE_DELIVERY` and `SIMULATE_DELIVERY`
- centralized delivery readiness/status logic in `app.py`
- updated the log-dump script to the active `delivery_logs` schema
- aligned dev/startup helper scripts with the current delivery behavior

---

## 1) Core delivery flow

```mermaid
flowchart TD
    A[Lead signs up or admin triggers resend] --> B[subscriber stored in `subscribers`]
    B --> C[`seed_reservoir_if_empty()` / `_insert_reservoir_batch()`]
    C --> D[`_select_delivery_article_id()` picks an issue]
    D --> E[`_build_unlock_email()` builds portal-link email]
    E --> F[`delivery_agent_send()`]
    F -->|live| G[Resend API]
    F -->|simulated| H[Local simulated send]
    F --> I[`delivery_logs` row written]
    G --> J[Recipient opens `/api/unlock-edition`]
    H --> J
    J --> K[Issue + archive rendered from `content_reservoir`]
```

---

## 2) Main code locations

### `app.py`

#### Delivery engine
- `current_resend_api_key()` — secure key lookup
- `_delivery_runtime_state()` — normalized delivery readiness/mode snapshot
- `delivery_agent_send(target_email, subject, html_content)` — the outbound email sender

#### Content source / issue preparation
- `generate_article_batch(topic)` — builds the rights-safe briefing HTML
- `seed_reservoir_if_empty(topic)` — fills the tank when inventory is empty
- `_insert_reservoir_batch(topic, count=5, mark_used=False)` — writes issues into `content_reservoir`
- `_select_delivery_article_id(topic)` — selects the issue used for delivery

#### Message construction and member access
- `_build_unlock_email(email, topic, article_id)` — creates the actual delivery email body
- `unlock_edition()` at `/api/unlock-edition` — validates token + renders the issue and archive

#### Admin delivery telemetry / controls
- `/api/admin/delivery-status`
- `/api/admin/delivery-batches`
- `/api/admin/debug-config`
- `/api/admin/run-diagnostics`
- `/api/admin/self-repair`
- `/api/admin/resend-welcome`
- `/api/office/test-fire`
- `/api/admin/force-fill-reservoir`
- `/api/admin/pump-water-tower`
- `/api/admin/legal/reviews`
- `/api/admin/reservoir/status`

---

## 3) Database tables involved

| Table | Purpose |
|---|---|
| `subscribers` | lead/customer records, plan, join date, topic preference |
| `content_reservoir` | stored newsletter issues waiting to be sent or already used |
| `delivery_logs` | audit trail of every send attempt/result |
| `legal_reviews` | rights/compliance review status for generated issues |
| `app_settings` | toggles like auto-approval and auto-refill |
| `internal_comms` | operational activity feed |
| `agent_audit` | system/agent audit trail |

---

## 4) Delivery entry points

### Automatic / customer-triggered
- `POST /start-trial`
  - upserts the subscriber
  - seeds inventory if needed
  - chooses an issue
  - sends the unlock email

### Admin-triggered
- `POST /api/admin/resend-welcome`
  - resends the unlock email to a specific subscriber
- `POST /api/office/test-fire`
  - sends a manual test message to one or more addresses
- `POST /api/admin/force-fill-reservoir`
- `GET|POST /api/admin/pump-water-tower`
  - refill inventory used by delivery

### Reader-facing
- `GET /api/unlock-edition`
  - renders the delivered issue once the user clicks the email link

---

## 5) Environment variables that matter

### Required for real/live sending
- `RESEND_API_KEY`
- `SENDER_EMAIL`

### Optional
- `SENDER_DISPLAY_NAME`
- `FRONTEND_URL`
- `ADMIN_API_KEY`

### Simulation / local testing
Either of these now enables simulation mode consistently:
- `ALLOW_SIMULATE_DELIVERY=1`
- `SIMULATE_DELIVERY=1`

> Current behavior is **fail-closed** for real sending: if no Resend key is configured, the app will not send live mail unless simulation is explicitly enabled.

---

## 6) Support scripts connected to delivery

| File | Purpose |
|---|---|
| `scripts/send_direct_resend.py` | direct Resend API smoke test |
| `scripts/test_delivery_sim.py` | simulated delivery test |
| `scripts/live_fire_test.py` | explicit real-send test path |
| `scripts/dump_delivery_log.py` | dump recent `delivery_logs` rows for audit/review |
| `scripts/start-dev-server.ps1` | local Flask boot with simulation defaults |
| `scripts/start_waitress.ps1` | local Waitress boot with production-ish defaults |

---

## 7) What was cleaned up in this pass

### Completed
- removed inconsistent simulation handling between `SIMULATE_DELIVERY` and `ALLOW_SIMULATE_DELIVERY`
- centralized delivery-mode logic in `_delivery_runtime_state()`
- updated admin status/debug/diagnostic views to read from the same runtime state
- updated `scripts/dump_delivery_log.py` to use the current `delivery_logs` table and current column names
- updated dev/test scripts so they reflect the current delivery behavior more clearly

### Current state after cleanup
- source conflict markers are cleared from active source files
- `app.py` is editor-clean (`get_errors` returned **No errors found**)

---

## 8) Review notes / watch items

### Healthy design choices already present
- delivery is logged to `delivery_logs`
- simulation exists for safe local testing
- admin dashboard has delivery telemetry and recent batches
- the issue delivery path is linked to stored inventory instead of building a blank page on demand
- delivery is tied into the legal/compliance review flow

### Things to keep an eye on
- real sending still depends on a valid verified sender in Resend (`SENDER_EMAIL`)
- the unlock link token is convenience-oriented and should be hardened later if you want stronger tamper resistance
- provider failures are stored, but long-term analytics/reporting may benefit from a dedicated status dashboard or retry queue later

---

## 9) Quick review checklist

Use this if you want to sanity-check the system fast:

1. Open `admin.html`
2. Run the **Delivery** check from the dashboard
3. Confirm `/api/admin/delivery-status` shows the expected mode:
   - `live` if `RESEND_API_KEY` is set
   - `simulated` if simulation is enabled
   - `blocked` if neither is allowed
4. Review recent rows from `delivery_logs`
5. Test `POST /api/admin/resend-welcome` with a safe address
6. If needed, run `scripts/send_direct_resend.py` for a direct provider test

---

## 10) Bottom line

The delivery system is **functional, traceable, and reviewable**:
- **content preparation** comes from the reservoir
- **message delivery** goes through a single sender helper
- **telemetry** lives in admin routes and `delivery_logs`
- **reader access** is handled by the unlock endpoint
- **compliance** is tied into the same pipeline via `legal_reviews`

This file is intended to be the readable map for future review and cleanup passes.
