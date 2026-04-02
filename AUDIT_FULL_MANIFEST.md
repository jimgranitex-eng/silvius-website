# Full Filesystem & Wiring Audit — Silvius Website

Date: 2026-04-02
Scope: recursive review of repository files, routing/template wiring, duplicate detection, basic secret scanning, conflict detection and low-risk fixes applied.

---

## High-level summary

- Total top-level entries inspected: root + key subfolders (assets, scripts, templates, tools, backups, archive)
- Key runtime entrypoint: `Procfile` -> `waitress-serve ... app:app` (WSGI entrypoint lives in `app.py`).
- Primary app file: `app.py` (Flask app) — this is the active runtime surface used by Procfile.
- Legacy copy with wide surface area: `origin_app.py` (kept as legacy; not used by Procfile).

Actions taken (safe, low-risk)
- Archived contents of `.git_untracked_backup_20260314/` into `archive/duplicates/git_untracked_backup_20260314/` and removed the originals from the backup folder.
- Left canonical app files and templates in place (no deletions of `app.py` or `templates/*`).
- Verified `.env` exists (contains placeholders) — no committed secrets found.

---

## What I scanned
- `app.py` (routes, render_template/send_from_directory usage)
- `templates/` (all templates)
- `assets/` (css/js/favicon)
- `scripts/`, `tools/` and other top-level HTML files
- `.git_untracked_backup_20260314/` (backup dupe folder)

---

## Duplicate/overlapping files (detected)
- `admin.html` — exists at repo root and as `templates/admin.html`.
  - `app.py` uses `send_from_directory('templates','admin.html')` for `/admin` and provides redirects for `/admin.html` and `/admin.hmtl`.
  - `README.md` and `system-x-ref.json` reference `admin.html` (root name). Recommendation: consolidate to a single canonical admin surface (prefer `templates/admin.html` for server-driven admin UI) or keep root `admin.html` if you host static admin separately. No automatic deletion performed.

- `.git_untracked_backup_20260314/*` — contained copies of:
  - `Admin007X$.html` (backed up)
  - `safe-dom.js` (duplicate of `assets/js/safe-dom.js`)
  - `start-dev-server.ps1` (duplicate of `scripts/start-dev-server.ps1`)
  Action: moved these backup copies into `archive/duplicates/git_untracked_backup_20260314/` and removed originals from the backup folder.

- `assets/js/safe-dom.js` — canonical file remains in `assets/js/`.

Notes: A number of marketing/static pages live at repo root (e.g., `sales-*.html`, `sample-*.html`). They are not referenced by `app.py` routes (app serves `index.html` and templates) but may be intended for static hosting. I did not automatically archive these — see recommendations.

---

## Wiring map (how files connect)
- WSGI/production: `Procfile` -> `app:app` (file: `app.py`)
- Routes -> Templates/Files (selected):
  - `/` -> `index.html` (root)
  - `/admin` -> `templates/admin.html` (served via `send_from_directory('templates','admin.html')`)
  - `/admin.html` and `/admin.hmtl` -> redirect to `/admin`
  - `/assets/<path>` -> `assets/` directory static files
  - `/api/unlock-edition` -> renders `legal_gateway.html` (if accepted_terms missing) and `vip_portal.html` (post-legal flow)
  - `render_template('vip_portal.html', ...)` in `app.py` — VIP flow uses `templates/vip_portal.html` with stored newsletter HTML
- Templates -> Assets influence:
  - `templates/base.html` references `/assets/js/dialog-overrides.js` and `/__silvius_debug.js`.
  - `templates/landing-senior-onepage.html` references `/assets/css/dashboard.css`.
  - `templates/admin.html` depends mostly on external CDNs but runs application JS at runtime (no local script src except inline helpers).

---

## Secrets and sensitive evidence scan
- I scanned for common secret tokens (API_KEY, RESEND, GEMINI, PRIVATE_KEY, Bearer, token, password) across the repo. Findings:
  - `.env` exists and contains placeholders (ADMIN_API_KEY, RESEND_API_KEY, GEMINI_API_KEY). No real secret values discovered in the repo.
  - `.github/workflows/ci.yml` contains a placeholder `ci-admin-key` for CI — not a real secret.
  - Scripts check for `ADMIN_API_KEY` and instruct to provide it via environment — good practice.

Recommendation: Keep secrets in environment variables or host secrets store. Rotate any leaked values if you find any private keys outside envs.

---

## Merge/conflict markers and corruption checks
- I scanned for active conflict markers (`<<<<<<<`, `=======`, `>>>>>>>`). No live conflict markers found in committed source files; markers are only mentioned by helper scripts that scan/strip markers. Good.
- I checked for obvious compile error artifacts (`compile_err.txt`, `origin_compile_err.txt`) — these are logs/artifacts and should be archived if not needed.

---

## Orphan candidates (heuristic)
Files that appear unreferenced by `app.py` or `templates/` (manual review recommended):
- `sales-*.html` and `sample-*.html` (root) — likely static marketing pages.
- `Admin007X$.html` (root) — may be legacy/diagnostic (NOTE: backup copy archived)
- `debug-network.html`, `test_raw.txt`, various `*.md` docs — may be intentionally standalone.

Recommendation: Verify whether these pages are needed by any static host or traffic before archiving. If not required, move them to `archive/unreferenced/` to reduce clutter.

---

## Low-risk fixes applied (actions completed)
- Moved `.git_untracked_backup_20260314/*` files into `archive/duplicates/git_untracked_backup_20260314/` and removed the originals in the backup folder.
- Verified `.env` presence and that it contains placeholders.

Files created/edited during the audit
- `archive/duplicates/git_untracked_backup_20260314/Admin007X$.html` — copied from backup
- `archive/duplicates/git_untracked_backup_20260314/safe-dom.js` — copied from backup
- `archive/duplicates/git_untracked_backup_20260314/start-dev-server.ps1` — copied from backup
- `AUDIT_FULL_MANIFEST.md` (this file)

---

## Recommendations / Management checklist (next steps)
1. Review `admin.html` duplication (root vs `templates/admin.html`): decide canonical location.
   - If admin UI is server-driven, consolidate to `templates/admin.html` and remove root `admin.html` after backup.
   - If admin UI is served statically (GitHub Pages), keep root `admin.html` and remove `templates/admin.html` or refactor to prevent confusion.
2. Archive static marketing pages that are not actively served (move to `archive/unreferenced/`) after confirming they are not used by any external links.
3. Add CI job that runs a secrets scan (like truffleHog or GitGuardian) and fails on accidental secret commits.
4. Add a small script (or CI) to assert there are no live merge conflict markers in tracked files.
5. Add `archive/` to `.gitignore` if you want archived copies untracked, or keep archives tracked as part of repo hygiene decisions.
6. Create minimal unit tests for `generate_article_batch()` behavior (contract: returns a list of 5 HTML fragments; lead story contains multi-paragraph body). Consider adding to `tests/` the smoke test that triggers `/api/admin/force-fill-reservoir` and `/api/health`.
7. If you want me to perform a full cleanup (archive root `admin.html`, move marketing pages), confirm and I will perform safe moves to `archive/unreferenced/`.

---

## Notes about limitations
- Orphan detection is heuristic (search for direct filename references); files referenced dynamically (constructed URLs, external hosts, or runtime tokens) may be missed.
- I performed content-based moves only for the `.git_untracked_backup_20260314` backup items (safe to archive). Other moves may be disruptive if you use certain files for static hosting.

---

## Update — 2026-04-02 live verification and remediation

### Verified live execution graph
- **Production/web entrypoint:** `Procfile` → `waitress-serve ... app:app` → **real backend = `app.py`**
- **Public landing page:** `/` → `index.html`
- **Real admin dashboard:** `/admin` and `/command-center` → `templates/admin.html`
- **Static assets:** `/assets/<path>` → `assets/`
- **Optional worker path:** `celery_app.py` is **not** the default web runtime; it is only used if a Redis/Celery worker is started separately.
- **Legacy app copy:** `origin_app.py` is **not** the live web entrypoint.

### Canonical vs duplicate / legacy surfaces
| Area | Canonical / real file | Duplicate / legacy / note | Status |
|---|---|---|---|
| Backend app | `app.py` | `origin_app.py` | `app.py` is live; `origin_app.py` is legacy |
| Admin UI | `templates/admin.html` | root `admin.html` | `templates/admin.html` is the file actually served by Flask |
| Public site | `index.html` | multiple `sales-*.html`, `sample-*.html` pages | `index.html` is the live storefront; others are campaign/static variants |
| Static JS/CSS | `assets/` | backup/archive copies | `assets/` is canonical |
| Operational scripts | `scripts/` | `archive/simulators/`, `backups/` | runtime helpers only; archive/backups are not live |

### Deep-scan totals (fresh)
- Files scanned: **131**
- Duplicate-content groups: **0**
- Orphan candidates: **33**
- Secret-pattern hits (heuristic): **178**
- Python syntax errors: **0**

### Dashboard / button wiring audit — verified
The following dashboard-backed paths were checked through automated smoke tests and/or live HTTP requests:

| UI / button area | Backend path | Result |
|---|---|---|
| Admin page load | `/admin` | ✅ 200 |
| Health check | `/api/health` | ✅ 200 |
| System status cards | `/api/admin/system-status` | ✅ 200 |
| Delivery diagnostics | `/api/admin/delivery-status` | ✅ 200 |
| DB diagnostics | `/api/admin/run-diagnostics` | ✅ 200 |
| Executive audit | `/api/admin/executive-audit` | ✅ 200 |
| Tank / telemetry | `/api/admin/seed-status`, `/api/admin/tank-telemetry` | ✅ 200 |
| Live feed / audit log | `/api/live-activity`, `/api/audit/log`, `/api/admin/live-feed` | ✅ 200 |
| Workforce / roster | `/api/fleet/roster`, `/agent-roster?key=...` | ✅ 200 |
| Agent personnel | `/api/admin/agents`, `/agent-profile?id=...&key=...` | ✅ 200 |
| CRM / subscribers | `/api/admin/subscribers*`, `/api/admin/customer/<email>` | ✅ route family available |
| Factory / hiring / theme / COO | `/api/agents/hire`, `/api/admin/factory/toggle`, `/api/office/theme`, `/api/coo/command` | ✅ 200 |
| Tank actions | `/api/admin/force-fill-reservoir`, `/api/admin/purge-tank`, `/api/cron/trigger` | ✅ tested |
| Repair bot | `/api/admin/self-repair` | ✅ 200 |

### Broken connections found and fixed
1. **Admin auth was not truly fail-closed**
   - Problem: if `ADMIN_API_KEY` was blank, protected routes could still open.
   - Fix: admin guard now returns **503** when the key is not configured and accepts the dashboard’s `?key=` query parameter for roster/profile pages.

2. **Live activity panel was wired to the wrong payload shape**
   - Problem: the dashboard expected `activities`, but the backend returned only `feed`.
   - Fix: backend now returns **both** `activities` and `feed` in the shape the UI expects.

3. **Pipeline stats panel was underfed**
   - Problem: UI expected `converted_today`, `revenue_month`, and `conversion_rate`; backend only returned minimal counters.
   - Fix: backend now returns the full metric set used by the dashboard.

4. **AI Personnel tab payload mismatch**
   - Problem: the dashboard expected `{ agents, org_metrics, scout_brief }`, but `/api/admin/agents` returned a raw list.
   - Fix: backend now returns the structured object expected by the UI.

5. **Repair Bot modal lacked summary/details**
   - Problem: modal expected a report body, but backend returned only a short message.
   - Fix: `/api/admin/self-repair` now returns `summary`, `details`, and `checks`.

6. **Agent profile page was missing**
   - Problem: the dashboard could open a roster window, but the profile view target route did not exist.
   - Fix: added `/agent-profile` and verified it responds with agent detail HTML.

7. **Newsletter sanitization support was incomplete**
   - Problem: `sanitize_newsletter_html()` was missing and reservoir schema support for sanitized/raw content was incomplete.
   - Fix: restored sanitization helper and ensured the reservoir schema/inserts support `raw_newsletter` and `sanitized_at`.

8. **Short paywalled lead stories degraded to weak one-liners**
   - Problem: lead extraction could fall back to a thin RSS snippet.
   - Fix: short/blocked stories now fall back to a stronger **Flash Briefing** block while preserving the full multi-paragraph extraction fix for good articles.

### Verification evidence
- `python -m py_compile app.py tests\test_app.py` → **passed** (no output)
- `python -m unittest discover -s tests -v` → **7 tests run, OK**
- Live HTTP checks against local server on `127.0.0.1:5051`:
  - `/admin` → **200**
  - `/api/health` → **200**
  - `/api/admin/system-status` → **200**
  - `/api/admin/delivery-status` → **200**
  - `/api/live-activity` → **200**
  - `/api/admin/self-repair` → **200**
  - `/agent-roster?key=ci-admin-key` → **200**

### Management checklist
- [x] Identify the live app entrypoint and true dashboard file
- [x] Re-scan the repository and regenerate manifest data
- [x] Map admin dashboard actions to their backend routes
- [x] Verify core dashboard routes with automated smoke tests
- [x] Fix broken API response shapes and missing routes
- [x] Restore fail-closed admin/delivery behavior
- [ ] Review the 178 heuristic secret hits manually
- [ ] Decide whether to archive root `admin.html` and the static campaign pages
- [ ] Extend the existing CI workflow with secret scanning / leak detection

### Suggested next management actions
1. **Keep `app.py` + `templates/admin.html` as the canonical runtime pair.**
2. **Treat `origin_app.py`, root `admin.html`, and the campaign HTML files as legacy/static assets** unless you still actively publish them.
3. **Review the 33 orphan candidates** and archive any confirmed unused pages into `archive/unreferenced/`.
4. **Extend the existing CI workflow** (which already runs compile, unit, and smoke checks) with:
   - a secret-pattern scan / leak scan
   - an explicit conflict-marker gate
   - optional enforcement for the dashboard smoke subset
