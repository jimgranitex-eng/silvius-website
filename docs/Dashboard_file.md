Dashboard — Complete Lay of the Land (Deep)

Date: 2026-04-12

Purpose
-------
This file is a deep, authoritative map of the Admin Dashboard (templates/admin.html) and everything it touches: UI elements, DOM IDs, buttons, JS functions, routed backend endpoints, SQL/DB interactions, periodic jobs, and cross-system flows. No source code is changed — this is documentation only.

Quick references
----------------
- Frontend view: `templates/admin.html` (primary dashboard markup + client JS)
- Backend endpoints: `app.py` (many /api/admin/* endpoints referenced below)
- Reservoir / content engine: `content_reservoir` table and engine functions in `app.py` and `build_premium_dossier` (V2 engine)

Top-level: what the Dashboard is
--------------------------------
- Single-page admin console that shows system health, delivery status, legal queue, workforce control, CRM, finance, audit logs, and a live "radio" feed.
- Runs client-side JS (in the template) that polls server endpoints, renders lists and tables, and exposes protected actions gated by an Admin Key.
- Central UX pattern: each interactive control either calls a small client-side function which in turn calls the API wrapper `api(path, opts, needsAdmin)` or directly opens a new admin page (`agent-roster`, `agent-profile`).

Global helpers & auth
---------------------
- getAdminKey() — resolves admin key from, in order: in-memory `window.sessionAdminKey`, `sessionStorage.silvius_admin_key`, `cookie silvius_admin_key`, or `?key=` URL param.
- hasAdminKey() — truthy check for getAdminKey()
- adminHeaders() — builds headers for admin requests, adding `X-Admin-Key` if present.
- api(path, opts, needsAdmin) — wrapper used everywhere in the dashboard to call backend JSON endpoints. It sets credentials:'include', applies headers (adminHeaders if needed), and throws on non-2xx.
- showAdminKeyInput(), saveAdminKeyFromInput(), clearAdminKeyFromInput() — UI helpers to set/verify admin key. saveAdminKeyFromInput() first tries server-side login POST `/api/admin/login` (creates HttpOnly cookie), then falls back to header verification against `/api/admin/debug-config`.

Navigation & tab system
-----------------------
- Tabs are panels with id `tab-<name>` (e.g. `tab-executive`, `tab-legal`, `tab-crm`).
- `switchTab(tab)` does:
  - hide all `.tab-content`
  - show the requested `tab-<name>` panel
  - calls load functions for tabs when admin key is present (e.g. `loadSubscribers()`, `loadFinance()`, `refreshAgentStatus()`)
- Common tabs: executive, service, growth, finance, audit, legal, factory, marketing, personnel, workforce, crm, pass

Global timing / polling
-----------------------
- `updateSystemStatus()` runs every 8s when admin key is present (setInterval). It calls `/api/admin/system-status` and updates the main revenue/tank/paid/trial counters.
- `loadCrmData()` runs on load and every 15s.
- Live QA feed (`loadQaFeed`) runs every 10s.
- `checkBackendAndRevealAdmin()` runs every 15s to decide whether the admin panel should reveal admin controls.

Core UI regions — DOM IDs and responsibilities
---------------------------------------------
(Extracted and normalized from `templates/admin.html`)

Header / Global status
- `backend-dot` — small status dot updated by `runHealthCheck()`.
- `backend-status-label` — text label 'Backend: Online/Offline'.
- `set-admin-btn` / `admin-key-inline` / `admin-key-input` — set admin key inline.
- Primary revenue and counts (multiple places): `live-revenue-display`, `stat-total-revenue`, `stat-revenue`, `stat-active`, `stat-active-subs`, `stat-paid`, `stat-paid-subs`, `stat-trial`, `stat-trial-subs`, `metric-today`, `metric-conversion`.
  - These are updated by `updateMetrics()` and `updateSystemStatus()` using `/api/admin/stats` and `/api/admin/system-status`.

Engine / Reactor controls
- Elements: `engine-status-badge`, `engine-pulse`, `engine-status-text`, `engine-toggle-btn`, `btn-text` (button label inside engine control), `engine-toggle-btn` is wired to `toggleEngine()`.
- JS functions & endpoints:
  - `checkEngineStatus()` — GET `/api/admin/engine/status` (calls updateEngineUI based on `data.engine_state`).
  - `toggleEngine()` — POST `/api/admin/engine/toggle`.
  - `manualIgnition()` — POST `/api/cron/trigger` (runs a content generation cycle). Called from "Manual ignition" button.
  - `forceFillReservoir()` — POST `/api/admin/force-fill-reservoir`. Kicks off an asynchronous background refill.
  - `triggerNuclearFallout()` — POST `/api/admin/nuclear-fallout` (destructive purge — guarded by auth code input `nuclear-code`).
  - `resetTestAccount()` — POST `/api/admin/reset-test-account` (resets the test mailbox/library).
- Visual state updated by `updateEngineUI(state)` which sets badge, pulse color, button text & styling based on state: ONLINE / LOCKED / OFFLINE.

Executive tab (COO / master controls)
- Master COO order: textarea `master-order`, button data-call `sendMasterOrder` which runs `sendMasterOrder()`.
  - `sendMasterOrder()` POSTs to `/api/coo/command` with {command: <text>} and writes audit response into `coo-response` UI block.
- Offline Sales & Manual Override: inputs `manual-email`, `manual-topic`, `manual-plan`, buttons `manual-upgrade-btn` and `manual-upgrade-test-btn`.
  - `manualUpgrade()` → POST `/api/admin/manual-upgrade` (headers include `X-Admin-Key`).
  - `manualUpgradeTest()` → POST `/api/admin/manual-upgrade?key=<adminKey>` (test/trial plan payload).

Master Power Control / Kill switch
- `master-kill-btn` toggles emergency stop via `toggleMasterPower()`.
  - If killing: POST `/api/admin/kill-switch` (makes master offline and persists). If resuming: POST `/api/admin/resume`.
- `toggleDivision(div)` toggles `/api/admin/division/{div}/stop` or `/api/admin/division/{div}/start`.
- `toggleFactory()` POST `/api/admin/factory/toggle` with {enabled: true/false}.
- Kill-log panel: `kill-log` receives append-only lines via `addToKillLog()`.

Workforce / Agent Factory
- Hire controls: `hire-scout-count`, `hire-closer-count`, `hire-specialist-count` with `data-call=