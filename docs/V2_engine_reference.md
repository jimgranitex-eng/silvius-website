# V2 Engine & Writing System — Reference

Date: 2026-04-12

Purpose: a single, persistent reference documenting the content generation (V1 & V2), input/output operations (what writes where and what reads what), sanitization, legal gating, delivery, and admin flows. Use this file for future edits, grooming, and safe changes. This file is read-only documentation — it does not modify runtime code.

---

## Quick map

- Primary implementation: `app.py` (content engines, DB helpers, sanitization, legal gate, delivery, endpoints)
- Rendering template: `templates/vip_portal.html` — injection point: `{{ article_content|safe }}` (div id `article-content-root`)
- Admin UI: `templates/admin.html` — front-end mapping to admin endpoints
- New doc file: `docs/V2_engine_reference.md` (this file)

---

## High-level architecture

1. Content generators (engines)
   - V1: `generate_article_batch(topic)` — exploratory, multi-source extraction using RSS, Newspaper, BeautifulSoup, and the Gold Sieve to produce multiple article HTML fragments.
   - V2: `build_premium_dossier(topic, force_recipe=False)` — stable single-issue formatter that guarantees a full-length HTML tranche for a topic and robust hero/recipe handling.

2. Sanitization & post-processing
   - `sanitize_newsletter_html(html_content)` — primary sanitizer (regex cleanup + `bleach` when available). Also calls `move_links_to_bottom()` (currently a minimal/no-op placeholder) to separate inline links into a bottom reference list.

3. Storage (primary canonical store)
   - `content_reservoir` table: stores `finished_newsletter` (sanitized HTML) and `raw_newsletter` (original generated HTML) per `niche_topic` for later rendering and auditing.

4. Legal gating & evaluation
   - `evaluate_content_compliance(...)` — marks content `approved` or `pending_manual` based on markers, image host licensing, and `AUTO_LEGAL_APPROVAL` settings. Legal review rows are persisted to `legal_reviews`.

5. Delivery & UI
   - `delivery_agent_send(target_email, subject, html_content)` — sends via Resend (controlled by `RESEND_API_KEY` and `SENDER_EMAIL`) and logs to `delivery_logs`. Fails-closed unless simulation env toggles allow simulated sends.
   - `unlock_edition` route renders `templates/vip_portal.html` and passes `article_content` = `finished_newsletter` from `content_reservoir`.

6. Admin controls
   - Admin endpoints (`/api/admin/*`) require `ADMIN_API_KEY` (or cookie session) and can force-fill the reservoir, read/approve legal reviews, check engine status, and query delivery/logging tables.

---

## Inputs (what the system consumes)

- External feeds & article pages
  - Primary external fetch: Google News RSS search (used by both engines) + curated feed lists for known niches.
  - Extraction targets: the original article `link` obtained from the RSS entry. `generate_article_batch` tries `newspaper` first then falls back to `BeautifulSoup` parsing with a set of pragmatic selectors.

- Environment variables
  - `SILVIUS_DB_PATH` / `DB_PATH` (sqlite DB path)
  - `RESEND_API_KEY` / `RESEND_API` (email provider API key)
  - `SENDER_EMAIL`, `SENDER_DISPLAY_NAME` (mail `From`)
  - `ADMIN_API_KEY` / `ADMIN_KEY` (admin protection)
  - `LICENSED_IMAGE_HOSTS` (comma separated allowed image hosts; defaults include Unsplash hosts)
  - `AUTO_LEGAL_APPROVAL`, `AUTO_TANK_REFILL` (toggles stored in `app_settings` and used by evaluate/seed flows)
  - `FRONTEND_URL` / `PUBLIC_BASE_URL` (used to construct `portal_link`)
  - `SIMULATE_DELIVERY`, `ALLOW_SIMULATION`, etc. (delivery simulation toggles)
  - `FLASK_ENV`, `APP_SECRET` (runtime behavior)

- Admin API & UI calls
  - `/api/admin/force-fill-reservoir` (POST with `{topic}`) — triggers V2 generator and writes to `content_reservoir`.
  - `/api/admin/legal/decision` (POST with `{article_id, status}`) — persists legal decisions.

- Subscriber signup
  - `/start-trial` (POST JSON `{email, topic}`) — writes into `subscribers`, calls `seed_reservoir_if_empty(topic)`, then selects an unused `content_reservoir` row, marks `is_used=1`, inserts into `subscriber_issues`, constructs an unlock token and attempts to email the operator via `delivery_agent_send()`.

---

## Outputs (what the system writes / produces)

- DB writes (primary targets)
  - `content_reservoir` (INSERT/UPDATE): `niche_topic`, `finished_newsletter`, `raw_newsletter`, `sanitized_at`, `is_used`, `created_at`.
  - `legal_reviews` (INSERT/UPDATE): compliance metadata (`status`, `image_mode`, `text_mode`, `auto_approved`, `notes`, `checked_at`, `approved_at`).
  - `subscribers` (INSERT/UPDATE): signup events, plan, preferences.
  - `subscriber_issues` (INSERT): pairing of `email` to `article_id` when an issue is reserved.
  - `delivery_logs` (INSERT): log of email sends (provider response redacted/shortened).
  - `issue_ratings` (INSERT/UPDATE): ratings per email+article.
  - `agent_audit`, `agent_shifts`, `revenue_ledger`, etc. for observability.

- Email sends
  - HTML sends via `delivery_agent_send()` (Resend) or simulated writes to `delivery_logs` when simulation toggles are active.

- Rendered UI
  - `unlock_edition` route returns `vip_portal.html` rendered with `article_content` = `finished_newsletter` (safe HTML already sanitized server-side).
  - Client-side DOM scripts in `vip_portal.html` (`applyImageGrading`, `submitRating`, `copyBriefingLink`, `toggleTheme`) perform presentation-only transformations and local-only UX writes unless an admin/API hook is invoked.

---

## V2 engine (function: `build_premium_dossier(topic, force_recipe=False)`) — deep details

Purpose: produce a single, robust HTML fragment with guaranteed structure and imagery suitable for direct insertion into the `vip_portal` template. Designed to be deterministic, fail-safe, and to minimize runtime errors in production.

Flow:
1. Determine `topic_text` and `is_culinary` flag (detects food/kitchen topics). `force_recipe` overrides the culinary gating.
2. Query construction: build a Google News RSS search URL using the quoted topic.
3. Fetch the RSS and select the first entry. The engine prefers the first RSS entry as the lead.
4. Attempt deep extraction of the lead link by performing an HTTP GET on `lead_link` and running BeautifulSoup to collect `<p>` nodes. Apply heuristics to filter out short text and marketing words (e.g. `subscribe`, `newsletter`).
5. Fallback paragraphs: If extraction yields fewer than 3 paragraphs, the engine uses a small fallback set of hardcoded operator-paragraphs so the dossier is never empty.
6. Build `clean_p` (de-duplicated, sanitized paragraphs) and assemble `body_html` with guaranteed structure:
   - Section headers: `I. Core Intelligence`, `/// Analyst Context`, `II. Market Trajectory`.
   - Substitutions: first-person pronouns (`I`, `we`, `our`, etc.) are replaced with `field operatives` to reduce editorial tone.
7. Optional: include `recipe_html` when `is_culinary` or when `force_recipe=True`. The recipe block includes an `<img>` tag with `object-fit:cover` and a canned list of recipe options (hero images are from Unsplash).
8. Hero image selection: default hero image per niche or a culinary-specific hero.
9. Returns a single-element list `[master_html]` (the system expects lists in some flows; callers like `seed_reservoir_if_empty` will duplicate if only one element exists).

Important notes:
- The V2 engine is intentionally conservative regarding link extraction; it uses BeautifulSoup selectors and ignores obvious subscribe/advertise fragments.
- Image URLs are external (`images.unsplash.com`) and are considered licensed by default via `evaluate_content_compliance()` unless `LICENSED_IMAGE_HOSTS` overrides.

---

## V1 engine (`generate_article_batch(topic)`) — deep details

Purpose: an exploratory, multi-entry scraper + synthesizer intended to return multiple candidate HTML fragments. It contains more aggressive extraction logic and the `the_gold_sieve` summarizer.

Key behaviors:
- Gathers RSS feeds from a list of topic-specific feed URLs and a Google fallback.
- Uses `newspaper.Article` (if installed) for quick article parsing; falls back to `BeautifulSoup` extraction with multiple CSS selectors.
- `extract_long_text(link)`: tries `newspaper` then BeautifulSoup; collects candidate paragraphs, deduplicates, and returns up to 18 paragraphs.
- `the_gold_sieve(raw_paragraphs)`: a mechanical sentence-scoring function that:
  - Splits paragraphs into sentences, filters short fragments, and scores sentences using heuristics: penalize first-person language, favor medium-length sentence (60–200 chars), boost when digits are present.
  - Returns the top-scored sentence as the executive nugget.
- The engine builds `master_html` fragments that include:
  - Executive summary bullet list (from split of the golden nugget)
  - Framed hero image (via `get_topic_image()` or fallback)
  - Secondary dossier and recipe insertion logic (seasonal recipes keyed by month)

Image handling:
- `get_fallback_image(index)` and `get_topic_image(topic_str, seed_string)` provide deterministic image URLs chosen from internally curated Unsplash pools.
- The code attempts to keep a stable pool to avoid dead/404 images; still, external image hosts can change and the legal evaluation step accounts for host whitelisting.

Return shape:
- `articles`: a list of HTML fragments of length up to `min(5, entries)` produced from the feed entries.

---

## Sanitization pipeline

- `sanitize_newsletter_html(html_content)` steps:
  1. Strip `<script>` and `<style>` by regex.
  2. Remove inline `on*` handlers and `javascript:` pseudo-URLs.
  3. Call `move_links_to_bottom(content)` — this is a placeholder and currently a no-op in the codebase (documentation: links are not moved unless the placeholder is implemented).
  4. When `bleach` is available, run a controlled whitelist sanitizer with `allowed_tags`, `allowed_attrs`, and a `CSSSanitizer` (allowed CSS properties include visual layout properties). If `bleach` is not available, best-effort fallback returns cleaned string.

Consequences & cautions:
- The sanitizer keeps `<img src='...'>` attributes but will strip `onerror` and `onclick` handlers via regex earlier.
- Inline links are kept in sanitized HTML, but `move_links_to_bottom` must be implemented to fully enforce a bottom reference list (currently this logic is not active).

---

## Legal evaluation & gate

- `evaluate_content_compliance(topic, original_title, source_url, image_url, html_content)` determines:
  - `text_mode`: `'curated'` if the generated content contains digest markers (e.g. `fair use notice`, `curated synthesis`, `silvius executive summary`, `silvius intelligence //`), otherwise `'needs-review'`.
  - `image_mode`: `'house_visual'` (embedded base64 SVG), `'licensed_external'` (host in `LICENSED_IMAGE_HOSTS` or Unsplash), `'editorial_reference'` (has a source note and a resolved image), or `'blocked_external_source'`.
  - `status`: `'approved'` or `'pending_manual'` depending on `_auto_legal_approval_enabled()` and whether `text_mode == 'curated'` and `image_mode` is acceptable.

- `record_legal_review(article_id, review)` writes/overwrites the `legal_reviews` row for an article. `backfill_missing_legal_reviews(limit)` can seed legal rows for historical content.

- Admin flows:
  - `/api/admin/legal/reviews` — list legal reviews (auto-backfill for historical rows)
  - `/api/admin/legal/decision` — set `approved`/`declined`/`pending_manual` for a specific article.

---

## DB schema overview (from `ensure_basic_tables()`)

- `subscribers` (id, email UNIQUE, plan, join_date, last_engaged, status, verified_at, ab_version, visitor_id, topic_preference)
- `content_reservoir` (id, niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used INTEGER DEFAULT 0, created_at)
- `delivery_logs` (id, target_email, subject, status, provider_response, created_at)
- `agent_audit` (id, timestamp, agent, task, source, output, compliance, reason)
- `agent_shifts` (id, agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status)
- `internal_comms` (id, timestamp, sender, message)
- `landing_analytics` (id, page, visitor_id, event_name, created_at)
- `app_settings` (key PRIMARY KEY, value, updated_at)
- `legal_reviews` (id, article_id UNIQUE, topic, original_title, display_title, source_url, source_domain, image_mode, text_mode, status DEFAULT 'pending_manual', auto_approved INTEGER DEFAULT 0, notes, checked_at, approved_at)
- `revenue_ledger` (id, timestamp, source, amount)
- `subscriber_issues` (id, email, article_id, sent_at, UNIQUE(email, article_id))
- `issue_ratings` (id, email, article_id, rating, created_at, UNIQUE(email, article_id))

Note: Primary schema is created by `ensure_basic_tables()` at module import. If you intend to migrate schemas, update that function carefully and provide migration scripts.

---

## Key routes (I/O mapping)

- Write operations (server-side endpoints that create or mutate state):
  - `POST /start-trial` — Input: `{email, topic}`. Writes to `subscribers`, calls `seed_reservoir_if_empty(topic)`, reserves an unused `content_reservoir` article (marks `is_used=1`), creates `subscriber_issues` row, and attempts `delivery_agent_send()` to the subscriber with a portal unlock link.
  - `POST /api/admin/force-fill-reservoir` — Admin-only: calls `build_premium_dossier(topic)` and INSERTs into `content_reservoir` then records legal reviews.
  - `POST /api/admin/legal/decision` — Admin-only: set legal status for a specific `article_id`.
  - `POST /api/rate-issue` — Accepts `{email, article_id, rating}` and writes to `issue_ratings` (idempotent upsert by email+article).

- Read operations (rendering and admin queries):
  - `GET /api/unlock-edition?token=...&accepted_terms=true` — Decodes token, fetches reservoir row, and renders `vip_portal.html` with `article_content` set.
  - `GET /api/admin/seed-status` — Admin-only status about the reservoir counts.
  - `GET /api/admin/reservoir/status` — Admin-only: per-topic counts and readiness.
  - `GET /api/admin/engine/status` — Admin-only engine health and recent fill/delivery times.
  - `GET /api/admin/legal/reviews` — Admin-only: list of legal reviews.

Security notes:
- Admin endpoints check either `session['admin_authenticated']` or the header `X-Admin-Key` or `Authorization: Bearer <key>` using `current_admin_api_key()`.
- Unlock tokens: `_encode_unlock_token(email, article_id)` uses URL-safe base64 of `"email|article_id"`. `_decode_unlock_token` fixes padding and decodes; be careful if tokens are copied/transferred between systems that strip padding.

---

## Delivery behavior

- `delivery_agent_send()` uses the `RESEND` API (via `requests.post` to `https://api.resend.com/emails`) if `RESEND_API_KEY` is configured.
- If `RESEND_API_KEY` is missing but simulation is allowed (`SIMULATE_DELIVERY` or similar env), the send is logged with status `simulated`.
- Provider responses are redacted for emails and truncated before writing into `delivery_logs` to minimize PII exposure.

---

## Template integration & client-side behavior

- `templates/vip_portal.html` receives `article_content` (sanitized HTML) and inserts it into
  ```html
  <div id="article-content-root">{{ article_content|safe }}</div>
  ```
- The template runs `applyImageGrading()` on DOMContentLoaded, which wraps most `<img>` elements into `.intelligence-image-frame` / `.intelligence-image-container` and appends an attribution bar. This is a purely client-side cosmetic transformation.
- Client actions that are _local-only_ on the page: Print, Email Link (clipboard), Share (navigator.share fallback), local `submitRating()` (may be local-only in lean mode). Admin actions and persistent writes go through API endpoints described above.

---

## Operational guidance & editing notes (how to safely change behavior)

- When modifying generation logic:
  - Prefer conservative changes in `build_premium_dossier` to maintain stable HTML shape (hero image div, `briefing-document` wrapper, `Compliance ID` footer). Consumers (templates and downstream email rendering) depend on predictable structure.
  - If you change how images are embedded (e.g., switch to CDN proxied images), update `evaluate_content_compliance()` accordingly (image host whitelisting) and adjust `LICENSED_IMAGE_HOSTS`.

- When modifying sanitization:
  - `sanitize_newsletter_html()` is central to legal safety. Keep `bleach` usage and allowed tags/properties narrow. Any expansion of allowed tags creates legal/exfiltration risk.
  - Implement `move_links_to_bottom()` if you want to centralize attribution links — test across several historical `raw_newsletter` rows first.

- When modifying DB schema:
  - Add migration scripts; `ensure_basic_tables()` is safe for idempotent creation but does not migrate or change existing column semantics.

- When modifying delivery:
  - Keep simulated send behavior and logging to `delivery_logs` intact for troubleshooting.

- When modifying legal flows:
  - `backfill_missing_legal_reviews()` is used by admin endpoints to seed missing rows — run it manually after schema changes that add new compliance columns.

---

## Function quick-reference (all in `app.py`)

- Content generation: `generate_article_batch`, `build_premium_dossier`
- Extraction helpers: `extract_long_text`, `the_gold_sieve`, `_clean_text` (inner helper) 
- Image helpers: `get_fallback_image`, `get_topic_image`
- Sanitization: `move_links_to_bottom`, `sanitize_newsletter_html`
- DB helpers: `get_db`, `execute_sql`, `fetch_one`, `scalar`, `ensure_basic_tables`
- Seeding logic: `seed_reservoir_if_empty`
- Delivery: `delivery_agent_send`
- Legal: `evaluate_content_compliance`, `record_legal_review`, `backfill_missing_legal_reviews`
- Tokenization: `_encode_unlock_token`, `_decode_unlock_token`
- Rendering: `unlock_edition` (renders `vip_portal.html`)
- Admin endpoints: variety under `/api/admin/*` (seed-status, force-fill-reservoir, legal/*, reservoir/status, engine/status, etc.)

---

## Appendix: common pitfalls & troubleshooting

- Dead images: Unsplash or other hosts can invalidate URLs — prefer adding a small health-check that requests an image URL on generation and falls back to a known-good local asset or proxied CDN.
- `move_links_to_bottom()` not implemented: links may remain inline. If legal requires link relocation, implement and test carefully.
- Token padding issues: `_decode_unlock_token()` appends padding; verify tokens copied via URL parameters include expected characters.
- `bleach` availability: if `bleach` isn't installed, sanitization falls back to a regex-based strip — consider pinning `bleach` in `requirements.txt`.

---

If you want, next actions I can take (pick any):
- Implement and test a robust `move_links_to_bottom()` that extracts inline anchors and appends a reference section.
- Add a small health-check for hero image URLs and auto-replace broken images during seeding.
- Add a `docs/CHANGELOG_V2.md` template for future editorial changes.


---

End of file.
