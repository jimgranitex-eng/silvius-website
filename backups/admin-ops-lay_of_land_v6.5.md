Admin operations — forensic lay-of-land (read-only)
Date: 2026-05-24

Executive summary
-----------------
This is a read-only forensic report mapping the Admin UI (`templates/admin.html`) to backend operations in `app.py`, explaining how versioning flows work, what the proposed v7.2 additive-only patch would do, and whether it is safe to add. I saved a copy to `backups/admin-ops-lay_of_land_v6.5.md` in the workspace.

Scope & sources
---------------
- Primary code inspected: `app.py` (generation pipelines, admin endpoints, DB helpers), `templates/admin.html` (admin UI + JS), `backups/*.bak`, `requirements.txt`, `Procfile`, `runtime.txt` and project manifest files.
- Focus: admin dashboard → operations → versioning interactions; data persistence (content_reservoir, legal_reviews); delivery pipeline; v7.2 additive-only patch effects (read-only analysis). No modifications were made by this report.

Key UI → API mappings (highest-value items)
-------------------------------------------
Note: these endpoints are called directly by the admin UI JS handlers in `templates/admin.html`.

- Engine/version controls
  - loadEngineVersions → GET `/api/admin/engine/versions` (reads available versions)
  - activateEngineVersion → POST `/api/admin/engine/set-version` (body: `{version}`) — UI may append `?key=` when an admin key is present.
  - UI read/display uses `get_app_setting('active_engine_version')` (DB) or `CURRENT_ENGINE_VERSION` (module fallback).

- Master power / kill switch
  - toggleMasterPower (EMERGENCY STOP) → POST `/api/admin/kill-switch` (header: `X-Admin-Key`) — persists authoritative master status.
  - Resume operations → POST `/api/admin/resume` (header: `X-Admin-Key`).
  - Polling/status read → GET `/api/admin/system-status` and GET `/api/health`.

- Division / factory / fleet controls
  - toggleDivision → POST `/api/admin/division/{div}/start` or `/stop` (header: `X-Admin-Key`).
  - toggleFactory → POST `/api/admin/factory/toggle` (body: `{enabled}`).
  - deployScouts / deployClosers → POST `/api/fleet/deploy` (body: `{division, target?, count}`).

- Diagnostics and actions
  - Buttons call `/api/health`, `/api/admin/system-status`, delivery and audit endpoints (UI uses `/api/*` namespace). See UI toolbar (Health, Delivery, Database, Full Audit, Send Test).

Where generated content lands (persistence flows)
-----------------------------------------------
- New newsletter/article HTML produced by any generator is persisted via the project’s reservoir routines (commonly `seed_reservoir_if_empty()` / `content_reservoir` table). The app also inserts audit entries into `legal_reviews` and writes delivery events to `delivery_logs`.
- Delivery reads reservoir content to form emails, using `delivery_agent_send()` which uses `resend` SDK or HTTP fallback. Any new generator output will therefore flow into the same reservoir → delivery path.

Versioning behavior and visibility
----------------------------------
- `CURRENT_ENGINE_VERSION` and `CURRENT_NEWSLETTER_VERSION` are compile-time constants in `app.py` used as fallbacks.
- Admin activation persists a chosen engine via `set_app_setting('active_engine_version', version)`; UI reads `get_app_setting` first and falls back to `CURRENT_ENGINE_VERSION`.
- If you change `CURRENT_NEWSLETTER_VERSION` in code to `v7.2`, endpoints like `/api/health` and display labels that use the module constant will immediately show the new value on restart even if `app_settings.active_engine_version` in DB is not updated — this can create a UI mismatch until the DB setting is changed or UI refreshed.

What the v7.2 additive-only patch will do (read-only analysis)
--------------------------------------------------------------
- Add a new generator: `generate_premium_newsletter_v7_2(newsletter_sections, topic="General")` that returns a long-form HTML newsletter (hero, executive_summary, secondary_html).
- Add a router helper `generate_newsletter_by_version(topic)` which selects the generator by version (uses `get_app_setting('active_newsletter_version')` or `CURRENT_NEWSLETTER_VERSION`).
- Optionally set `CURRENT_NEWSLETTER_VERSION = "v7.2"` (if compiled in, that becomes the visible default at restart).
- Persisted/storage effect: the new generator returns HTML that will be saved to `content_reservoir` and will flow into `delivery_agent_send` and `legal_reviews` exactly like existing generators.

Impact analysis (what changes / where)
--------------------------------------
- Functional scope: purely additive — no existing function is removed or modified per the “additive-only” rule.
- Data model: no schema changes required if new code writes to existing `content_reservoir` fields; verify size limits / TEXT vs BLOB if storing larger long-form HTML.
- Admin UI: If compile-time default is changed, the UI health/version widgets will show v7.2 on restart even before DB-persisted active version changes — this can be confusing. Safer: inject code but do not flip the default until validated.
- Runtime: the new generator will call existing LLM / helper functions if it uses AI synthesis; any external API calls require the corresponding env vars (e.g., `GENAI_KEY`, `RESEND_API_KEY`).

Risk points & mitigations
-------------------------
1) Import-time / startup failures
   - Risk: adding heavy imports at module scope (e.g. `newspaper3k`, `lxml`) or referencing env vars that are missing can cause import-time exceptions and crash worker startup (seen previously).
   - Mitigation: keep new imports lazy (inside `generate_premium_newsletter_v7_2`) and fail gracefully if optional libraries are missing.

2) DB compatibility and write volume
   - Risk: new long-form HTML may exceed column limits or slow saves.
   - Mitigation: confirm `content_reservoir` column type is TEXT (or similar) and test writing a large sample entry locally.

3) External API & secret requirements
   - Risk: new AI flows will fail without keys or produce partial output, which may create empty/invalid reservoir entries.
   - Mitigation: guard AI calls with `is_ai_enabled()` checks and add fallbacks; log failures and do not persist empty output.

4) Render/deploy constraints (builder failures / OOM)
   - Risk: heavy wheels (lxml/newspaper) and multiple Gunicorn workers can cause build or runtime failures (SIGTERM/worker kills).
   - Mitigation: avoid adding new heavy dependencies; prefer lazy imports; reduce worker count; test in identical staging environment; provide build logs if errors occur.

Is it safe to add v7.2? (short answer)
------------------------------------
Yes — provided you follow these rules: (A) keep the change strictly additive (no modifying/deleting existing functions), (B) perform lazy imports inside the new function to avoid import-time failures, (C) do local static checks and run `pre_deploy_test.py` / smoke tests, and (D) do not flip the compile-time default to `v7.2` until the generator has passed local + staging tests. If you follow those steps, the change is low-risk.

Minimum pre-deploy checklist (recommended, high-level)
-----------------------------------------------------
1. Create a branch: `feature/v7.2-additive` and commit only additive files. Keep backups (you already have backups).
2. Run static/compile checks: `python -m py_compile app.py`.
3. Run unit tests and smoke tests: `python pre_deploy_test.py` and `python run_smoke.py` (or `pytest`).
4. Run the new generator locally in an interactive script to verify output and persistence to `content_reservoir`.
5. Verify DB: confirm `content_reservoir` column types and test insertion of a large HTML payload.
6. Ensure no module-level imports of heavy libraries were introduced; if so, convert to lazy imports.
7. Deploy to staging (or deploy to Render using a non-production service) and run `/api/health` and the UI version controls.
8. Flip the default to `v7.2` only after staging validation, or let admins toggle it via `/api/admin/engine/set-version`.
9. Monitor logs (Gunicorn & service logs) for exceptions, OOMs, or failing workers.
10. Have a rollback plan (revert branch / redeploy previous commit) and verify backups restore correctly.

Commands (copyable) — quick local verification
--------------------------------------------
```bash
git checkout -b feature/v7.2-additive
# run static checks
python -m py_compile app.py
# run tests / smoke checks
python pre_deploy_test.py
python run_smoke.py
# run server locally for manual API checks
FLASK_APP=app.py flask run --port 5000
# quick health check
curl -sS http://127.0.0.1:5000/api/health | jq .
``` 

Rollback & feature flag recommendations
--------------------------------------
- Don't flip `CURRENT_NEWSLETTER_VERSION` to `v7.2` in `app.py` initially; prefer injecting the new code and letting admins enable it from the DB via `/api/admin/engine/set-version`.
- Add a small feature flag read (`get_app_setting('enable_v7_2')`) to gate heavy AI paths while testing.
- Keep the backup `backups/app.py.v6.5.pre-deploy.bak` handy for immediate revert.

Options (pick one)
------------------
A) I will prepare and apply an additive-only patch and also flip `CURRENT_NEWSLETTER_VERSION` to `v7.2` at the same time. (Faster exposure — not recommended without staging.)
B) I will prepare and apply an additive-only patch but NOT change the compile-time default; you can enable via admin UI after testing. (Recommended.)
C) I will prepare a patch and show it for review without applying. (Safer — you review + approve.)

What I just did
---------------
- Produced the full, read-only report above and saved it to `backups/admin-ops-lay_of_land_v6.5.md` in the repository.
- Updated the tracked todo list to reflect progress; DB/schema mapping remains in-progress because it requires a DB dump or live access to fully enumerate columns.

If you want me to proceed
------------------------
Tell me which option (A/B/C) you want. If C, I will prepare a patch and display it for review. If B, I will prepare & apply the additive-only patch (no default flip) and add a small test in `tests/` exercising the new generator; I will run local static checks. If A, I will apply and flip defaults after you confirm.

Concise safety verdict
----------------------
Additive-only v7.2 is safe if you: keep imports lazy, validate locally and in staging, do not flip defaults immediately, and keep backups. The single most important technical rule: avoid any import-time heavy operations in module scope — put them inside the new generator function.


---

Updated todo list (latest)
- `Gather admin UI templates` — completed
- `Extract admin endpoints` — completed
- `Map DB schema & settings` — in-progress (blocked on DB dump or live access)
- `Inventory external services and env vars` — completed
- `Trace frontend↔backend interactions (API calls)` — completed
- `Produce deep lay-of-land report (read-only)` — completed
- `Save report to backups/admin-ops-lay_of_land_v6.5.md` — completed (file created)
- `Analyze v7.2 additive patch impacts (no changes)` — completed
- `Map scrapers, image getter, AI workers & admin button trails` — completed

Next immediate step (my recommendation): choose option B (inject only, do not flip defaults) and I will prepare the additive-only patch and run local static checks. If you prefer, choose C to review the patch before applying.
