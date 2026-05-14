# Silvius Website — Full Deep Audit & Lay of the Land

Generated: 2026-05-12

This document summarizes the entire repository state, architecture, runtime, deployment, operational flows, templates, DB schema, tests, known issues, and recommended next steps. It is intended as a single-source deep-audit for operators and engineers.

---

## 1) Top-level overview

- Project: Silvius (single-file Flask monolith app)
- Primary runtime: Python 3.11.x
- Entrypoint: `app.py`
- Purpose: autonomous intelligence newsletter builder: scrape → curate → sanitize → persist → deliver
- Key assets: `templates/`, `assets/`, `scripts/`, `backups/`, `tests/`

## 2) Architecture summary

- Monolithic Flask application in `app.py` containing:
  - Scraper logic (RSS, newspaper3k, BeautifulSoup fallback)
  - Curation logic (AI path vs Raw magazine builder)
  - Sanitization helpers (bleach + BeautifulSoup)
  - Persistence (SQLite via helpers in `app.py`, DB path from env or default)
  - Delivery (Resend SDK optional, HTTP fallback, and simulated mode)
  - Admin routes for reservoir, purge, diagnostics

- Background workers: optional Celery/Redis integration (present but optional)
- Deploy target: Render (auto-deploy on git push to origin/main assumed)

## 3) File map (high-level)

- `app.py` — core application. Contains feature flags, scraper, curation (AI/raw), validators, DB helpers, delivery, admin endpoints.
- `init_db.py` — DB creation script (creates tables `app_settings`, `subscribers`, `delivery_logs`, `content_reservoir`, `legal_reviews`).
- `templates/` — HTML templates for email and web preview
  - `newsletter_premium.html`, `vip_portal.html`, etc.
- `tests/` — unit tests: admin endpoints, delivery, AI fallback, sanitization
- `scripts/` — assorted tooling and checks
- `assets/`, `backups/`, `archive/` — supporting files

## 4) Important functions & flows

### generate_article_batch(topic)
- Fetches RSS via `feedparser` (if available)
- For each entry, tries `newspaper.Article` to extract `text` and `top_image`.
- Falls back to `requests` + BeautifulSoup to collect paragraphs and OG image.
- Builds `newsletter_sections` list: entries with keys `title`, `raw_text`, `image`, `link`.
- Collects hero image candidates in `hero_candidates` (selected later).
- Determines master hero: runs Domain Assassin heuristics then `is_valid_image` checks; falls back to `VAULT_MATRIX` topic-based images.
- Routes to AI or Raw path depending on `is_ai_enabled()`.

### Raw magazine builder
- Cleans paragraphs (strip HTML, filter short lines)
- Uses `the_gold_sieve()` to extract a short signal sentence
- Selects images per-section via `validate_and_select_image()` which returns `(image_url, reason)`
- Produces `finished_newsletter` HTML which is inserted into `content_reservoir`

### AI path
- `run_ai_task()` attempts to call Gemini SDK (if API key present). Otherwise falls back to `sanitize_article_html()` or conservative local formatter.

### Sanitization
- `sanitize_article_html(article_text, top_image=None)` uses `bleach` + BeautifulSoup to create safe HTML, unwraps anchor tags with images, scrubs raw URLs, and preserves a hero image.

### Persistence
- SQLite via `execute_sql()`, `query_sql()`, `fetch_one()`. DB path is `env(DB_PATH) or empire_customers.db`.
- `content_reservoir` stores `finished_newsletter` along with `niche_topic`, `is_used`, `created_at`.

### Delivery
- `delivery_agent_send(target_email, subject, html_content)`
  - Records initial audit row in `delivery_logs`
  - If Resend SDK available + RESEND_API_KEY, uses SDK to send
  - Else if API key present, uses HTTP POST to Resend
  - Else: simulates or blocks depending on `ALLOW_SIMULATE_DELIVERY` env

### Admin
- `require_admin_key` decorator enforces X-Admin-Key / Authorization Bearer header.
- Admin endpoints include purge/seed, diagnostics, delivery status, etc.

## 5) DB schema (current `init_db.py`)
- `app_settings (key, value, updated_at)`
- `subscribers (id, email, plan, join_date, last_engaged, status, topic_preference, verified_at, created_at)`
- `delivery_logs (id, email, target_email, subject, topic, source, referrer, status, provider_response, timestamp, created_at)`
- `content_reservoir (id, niche_topic, finished_newsletter, is_used, created_at)`
- `legal_reviews (id, article_id, topic, original_title, display_title, source_url, source_domain, image_mode, text_mode, status, auto_approved, notes, checked_at, approved_at)`

> NOTE: Some scripts and tests reference additional columns such as `raw_newsletter`, `sanitized_at`, `raw_source_data`. These are not currently created in `init_db.py` → schema drift.

## 6) Templates & rendering
- `newsletter_premium.html` — email template; expects `main_content | safe`.
- `vip_portal.html` — web preview; expects `article_content | safe`.
- Builder uses inline styles for email-friendly rendering.

## 7) Feature flags & env variables
- `ADMIN_API_KEY` — admin routes guard
- `RESEND_API_KEY` — delivery provider
- `ALLOW_SIMULATE_DELIVERY` — permit simulated sends
- `GEMINI_API_KEY` / `GENAI_API_KEY` — optional AI
- `DB_PATH` / `SILVIUS_DB_PATH` — alternate DB
- `FLASK_SECRET_KEY` / `ADMIN_COOKIE_SECRET` — session and admin

## 8) Tests & CI
- `tests/test_app.py`, `tests/test_ai_fallback.py` — unit tests show current expectations.
- Known failing tests: admin auth expectations, `sanitize_newsletter_html` missing alias, feedparser mocking shape, delivery simulation behavior, DB column expectations.

## 9) Known issues & recommendations (prioritized)

1. Schema drift (HIGH)
   - Tests and scripts expect `raw_newsletter`, `sanitized_at`, `raw_source_data`. Add these columns or migrate DB.

2. Test compatibility (HIGH)
   - Add compatibility aliases: `sanitize_newsletter_html = sanitize_article_html` and expose `feedparser = _feedparser` to allow tests mocking `app.feedparser.parse`.

3. Admin auth behavior (MEDIUM)
   - Tests expect a specific fail-closed behavior (503 message) when `ADMIN_API_KEY` blank — harmonize implementation with test/docs.

4. Image validation latency (MEDIUM)
   - `is_valid_image` performs HEAD and GET fallbacks; add caching or timeouts; consider parallelization if seeding many articles.

5. Template variable mismatch (LOW)
   - `newsletter_premium.html` expects `main_content`, `vip_portal.html` expects `article_content` — unify or ensure route passes expected variable.

6. Conflict marker cleanup (LOW)
   - Backup files contain `<<<<<<<` markers; strip to avoid false positives during CI.

## 10) Deployment & Render
- Standard flow: push to origin/main → Render auto-deploys (if linked service exists)
- Start command (recommended): `waitress-serve --host=0.0.0.0 --port=$PORT app:app`
- Ensure env vars set on Render: `ADMIN_API_KEY`, `RESEND_API_KEY`, `DB_PATH` (or use persistent DB), `REDIS_URL` if using Celery

## 11) Full operational checklist (copy/paste before production rollout)

1. Local verification
   - `python -m py_compile app.py`
   - `pytest -q` (expect to fix compatibility failures before merging to protected branches)
   - `python -c "from app import seed_reservoir_if_empty; print(seed_reservoir_if_empty('food'))"`

2. DB
   - Update `init_db.py` to include missing columns if tests/scripts need them OR update the callers.

3. CI
   - Add a CI check to fail on merge markers: search for `<<<<<<<`, `=======`, `>>>>>>>` in repo.

4. Render
   - Set env vars on the service
   - Confirm linked branch is `main` and auto-deploy is enabled
   - After push, check Render build logs and runtime logs

5. Post-deploy
   - Purge reservoir and trigger reseed in staging
   - Open VIP portal and send a sample to QA inbox
   - Validate images, layout, and links in multiple email clients

## 12) Actionable next steps I can run for you (choose one)
- Option A (recommended): Apply minimal compatibility fixes (aliases + DB DDL update), run tests and iterate until green, then push and trigger Render.
- Option B: I commit current changes in this workspace and attempt to push to `origin/main` (I will try; if remote auth fails, I will provide exact commands + output). Then provide Render checklist to trigger deploy.

---

End of audit.
