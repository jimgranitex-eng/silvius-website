# Lay of the Land — Audit Report

Date: 2026-04-14

Executive note
- Read-only reconnaissance. No files were modified while producing this report.
- Purpose: capture the current architecture and behavior for four targets: Food formatting, Memory Vault (dedup & tracking), Image assignment, and Delivery wiring.

---

## Target 1 — The successful "Food" format

Where the logic lives
- Primary generators:
  - `agents/content_engine.py` — modularized V2 engine implementing `build_premium_dossier(topic, force_recipe=False)`.
  - `v2_engine.py` — additive V2 variant (premium-feeds overlay, buried citations).
  - `app.py` — contains an in-file content curator and a labeled `V2_PREMIUM_DOSSIER_ENGINE`; also contains helpers used by generators.
- Helpers used: `extract_long_text()`, `_clean_text()`, `the_gold_sieve()`, `get_topic_image()`, `get_fallback_image()` and feed extraction via `feedparser`, `requests`, `BeautifulSoup` (and optionally `newspaper` library).

Exact flow and rules that cause rich Food output
- Topic detection: engines lower the topic string and test for culinary keywords (e.g., 'food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'), usually stored in a boolean named `is_culinary`.
- Recipe toggle: `show_recipe` is set when `is_culinary` is true or `force_recipe=True`. When true, generator appends a `recipe_html` block to the dossier.
- Recipe content: hardcoded seasonal recipe pools exist (in `app.py`) with `name`, `ing`, `inst`, and `img` (Unsplash URL). Engines also include fail-safe recipe HTML blocks.
- Deep extraction: for food topics the feed selection often targets long editorial pages (e.g., Eater), and the code attempts deep extraction (`newspaper`) then falls back to `BeautifulSoup` paragraph scraping. Food pages tend to yield many long `<p>` nodes; extraction therefore returns multiple paragraphs and the generated newsletter becomes long and robust.

Why other topics fall back to short paragraphs
- Paragraph filtering: extracted paragraphs are filtered by length and by noise words (e.g., 'subscribe', 'newsletter') — many non-food pages may fail this filter.
- Thresholds & fallback: when extraction yields fewer than the configured threshold (commonly <3 long paragraphs), the generator substitutes a small set of templated fallback sentences (e.g., "Initial telemetry suggests the X sector is experiencing rapid paradigm shifts"). This explicit fallback is the primary reason non-culinary topics can return short outputs.

Files to inspect for this behavior
- `agents/content_engine.py` — V2 generator flow and recipe block
- `v2_engine.py` — premium feeds variant and buried-citation footer
- `app.py` — content curator, `V2_PREMIUM_DOSSIER_ENGINE`, `season_recipes`, and generation helpers

---

## Target 2 — The Memory Vault (Deduplication & Tracking)

Schema & core tables (created by `ensure_basic_tables()` in `app.py`)
- `subscribers` — email, plan, join_date, last_engaged, status, topic_preference
- `content_reservoir` — `niche_topic`, `finished_newsletter`, `raw_newsletter`, `sanitized_at`, `is_used` (0/1), `created_at`
- `delivery_logs` — tracks outbound sends and provider responses
- `legal_reviews` — place to store compliance metadata per article
- `subscriber_issues` — `email`, `article_id`, `sent_at` with `UNIQUE(email, article_id)` enforced
- plus `issue_ratings`, `agent_audit`, `app_settings`, `revenue_ledger`, etc.

How generation writes into the vault
- `seed_reservoir_if_empty(topic)` is the canonical write path:
  - Calls `build_premium_dossier(topic)` (engine variant)
  - Calls `sanitize_newsletter_html(content)` to normalize and remove unsafe elements
  - `INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used, created_at)` — stores both sanitized and raw HTML
  - Calls `evaluate_content_compliance(...)` and then `record_legal_review(article_id, review)` (adapters; see caveat below)

How the system tracks which user received which article
- `subscriber_issues` is the explicit per-subscriber tracking mechanism
  - It stores `(email, article_id, sent_at)` and the `UNIQUE(email, article_id)` constraint prevents duplicate user/article records.
  - Code uses `INSERT OR IGNORE INTO subscriber_issues (...)` in flows like `start_trial()` to record assignment.
- `content_reservoir.is_used` is the global marker for pool-level consumption
  - Code selects `WHERE is_used = 0` to find unused items and sets `is_used = 1` when reserving/sending an article.

Duplicate prevention design (two-tier)
- Per-user dedupe: `subscriber_issues` + `UNIQUE(email, article_id)` with `INSERT OR IGNORE` ensures same recipient cannot be recorded receiving the same article twice.
- Pool-level dedupe: `content_reservoir.is_used` prevents global reuse of the same article once claimed.

Caveats & reality checks
- `legal_reviews` exists, but the default `agents/compliance_desk.py` implementation in this repository is a stub that logs and returns a conservative result — it does not persist to `legal_reviews` unless a real compliance module is plugged in.
- Some send paths mark `is_used` but may not insert `subscriber_issues` (global consumption vs per-recipient history). For strict per-user history, ensure every send path inserts `subscriber_issues`.

Files to inspect
- `app.py` — `ensure_basic_tables()`, `seed_reservoir_if_empty()`, `sanitize_newsletter_html()`, `start_trial()` and reserve/send flows
- `celery_app.py` — `seed_content_task`, `deliver_issue_task` and the Celery integration points
- `agents/compliance_desk.py` — default stubs for evaluate/record legal actions

---

## Target 3 — Image assignment & sourcing

Where images come from
- Curated Unsplash URLs (`images.unsplash.com`) are used throughout recipe items and hero image pools.
- Engines include topic-specific pools (e.g., `topic_images` map in `app.py`) and fallback pools (`get_fallback_image`).

How images are assigned
- Deterministic selection: `get_topic_image(topic_str, seed_string)` picks from a small curated pool for the topic and uses a seed (derived from title or similar) to vary the selection deterministically.
- Recipe images: `season_recipes` and other recipe pools have explicit `img` URLs embedded in the recipe data.
- Injection: generators include an `<img src='{hero_img}'>` hero block in the assembled HTML; `sanitize_newsletter_html()` ensures valid `src` attributes and sets `alt` text if missing.

Deduplication of images
- There is no global image-uniqueness enforcement: duplicates can and will occur based on pool size and selection method.

Files to inspect
- `app.py` — `get_topic_image()`, `get_fallback_image()`, `season_recipes` and recipe `img` URLs
- `agents/content_engine.py`, `v2_engine.py` — `hero_img` assignment and recipe blocks

---

## Target 4 — Delivery wiring (scrape → DB → delivery)

End-to-end components and flow
1. Generation/scrape
   - `build_premium_dossier()` implementations (in `agents/content_engine.py`, `v2_engine.py`, and `app.py`) fetch feeds via `feedparser` and `requests` → pick an entry → deep-extract using `newspaper` when available → `BeautifulSoup` fallback → collect long paragraphs
2. Sanitization & storage
   - `sanitize_newsletter_html(html_content)` (in `app.py`) strips `<script>`, `<style>`, `<iframe>`, removes inline event attributes and ensures `<img>` tags have `src`.
   - `seed_reservoir_if_empty(topic)` calls the engine, sanitizes each result and inserts into `content_reservoir` with both `finished_newsletter` (sanitized) and `raw_newsletter` (original).
   - Calls `evaluate_content_compliance()` and `record_legal_review()` (adapters; compliance desk may be a stub).
3. Reserve and send
   - `start_trial()` reserves next available content for a trial user, sets `is_used=1`, inserts into `subscriber_issues`, and calls `delivery_agent_send()`.
   - `celery_app.py` has `deliver_issue_task` that seeds the reservoir if needed, selects next unused article, sets `is_used=1`, and calls `delivery_agent_send()`.
4. Delivery agent & logging
   - `delivery_agent_send(target_email, subject, html_content)` (in `app.py`) sends via Resend (via API). It is fail-closed: missing `RESEND_API_KEY` blocks live send unless simulation is enabled.
   - Provider responses are redacted and logged into `delivery_logs` with statuses `sent`, `failed`, `error`, or `simulated`.
5. Scheduling & safety
   - `celery_app.py` provides tasks and includes Redis-based safety gates (circuit-breaker, rate-per-minute, daily quota).

Files to inspect
- `app.py` — `seed_reservoir_if_empty()`, `sanitize_newsletter_html()`, `delivery_agent_send()`, `start_trial()`
- `celery_app.py` — seeded tasks and `deliver_issue_task` implementation
- `agents/delivery_agent.py` — optional modular delivery agent if present (app prefers it when available)

---

## Edge cases & failure modes
- Short/fallback content: when extraction yields too few usable paragraphs, the engine intentionally falls back to templated filler sentences.
- Legal review persistence: default `agents/compliance_desk.py` is a conservative stub; to populate `legal_reviews` a real compliance adapter is required.
- Per-recipient history gaps: not all send routes insert `subscriber_issues`; some code paths mark `is_used` but do not create the per-recipient row.
- Images: small curated pools mean repeated use is likely; no global dedupe enforced.

---

## Quick "where to read" index (key files & anchors)
- `app.py` — `ensure_basic_tables()`, `sanitize_newsletter_html()`, `seed_reservoir_if_empty()`, `start_trial()`, `delivery_agent_send()`, `get_topic_image()`
- `agents/content_engine.py` — `build_premium_dossier()` (modular V2 generator)
- `v2_engine.py` — V2 additive premium-feeds implementation
- `agents/compliance_desk.py` — evaluate/record compliance (stub adapter by default)
- `celery_app.py` — `seed_content_task`, `deliver_issue_task`, Celery safety gates

---

## Recommended next steps (non-destructive suggestions)
- Ensure every send path inserts `subscriber_issues` for robust per-recipient history.
- Replace the `agents/compliance_desk.py` stub with a persistence implementation that writes to `legal_reviews` and honors auto-approval rules.
- Expand topic-specific feed lists or relax paragraph-length thresholds for topics that currently fall back too often.
- If image uniqueness matters, add a de-duplication stage or expand the curated pools.

---

End of report.

(Report created from read-only analysis of the repository on 2026-04-14.)
