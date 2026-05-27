# FULL DEEP OPS AUTOPSY

**Date:** 2026-05-05  
**Timestamp:** 2026-05-05_23-08-20  
**Scope:** Last 10 chat operations + current code/runtime verification + attached screenshot behavior  
**Mode:** Read-only forensic audit (no code edits)

---

## 1) Executive Verdict

Your system is **partially working**, but not fully trustworthy end-to-end yet.

- ✅ Core generation pipeline runs (`generate_article_batch`, sanitize, reservoir insert)
- ✅ Compile check passes (`python -m py_compile app.py` silent)
- ⚠️ Full tests are not green (pytest collection crashes due to `test_compile.py` calling `sys.exit(0)` at import)
- ⚠️ Delivery tracking is schema-drifted (`delivery_logs` lacks expected send-status columns), so delivery observability is weak
- ⚠️ UI can still appear successful for non-existent APIs due to `/api/<path:subpath>` catch-all mock route
- ⚠️ Screenshot symptom (“same messy/odd output”) is consistent with fallback-heavy or stale-reservoir behavior, not full AI-curated consistency

---

## 2) Last 10 Chats — What Changed vs What Did Not

### A) What changed

1. **Sanitizer/output formatting logic was repeatedly modified** in prior operations:
   - stronger link stripping
   - fallback image behavior
   - structured sections
2. **Source aggregation changed** from single lead to multi-source dossier mode in recent commit lineage.
3. **AI feature flag architecture was added** (`is_ai_enabled`, toggle API, admin button wiring).
4. **Git history includes multiple weld/restore commits** (examples from current log):
   - `b0b794c` Content weld multi-source one-hero
   - `f82aa43` restore sync point
   - `f65e091` formatting weld link purge
   - `736d819` aesthetic weld fallback image/layout
   - `af0c46e` / `466e844` AI feature flag architecture commits

### B) What did not change (or remains unresolved)

1. **Test health is not fixed** (still failing at collection stage due to test harness issue).
2. **Delivery logs schema is still minimal/legacy** in current DB (`id,email,topic,source,referrer,timestamp` only).
3. **Catch-all mock API still masks missing endpoints** by returning HTTP 200 JSON for unknown `/api/*` routes.
4. **Legal review flow still auto-approves** (`auto_approved=1`) rather than strict manual legal gating.
5. **User-visible output variance remains** (as seen in screenshot), likely from mixed fallback/cached content and config/runtime variance.

---

## 3) Verified Test / Build State (Current)

### Compile
- Command: `python -m py_compile C:\workspace\silvius-website\app.py`
- Result: **PASS** (silent)

### Pytest
- Command: `pytest -q C:\workspace\silvius-website`
- Result: **FAIL (internal error during collection)**
- Root cause evidence:
  - `test_compile.py` executes `sys.exit(0)` at import
  - Pytest raises internal collection error (`SystemExit: 0`)
- Interpretation:
  - This is not proof that app runtime is broken; it is proof test suite is currently unreliable/blocked at collection.

---

## 4) Newsletter Delivery Ops — “Running wild?”

## Current DB facts (observed)

- `content_reservoir`: total **2**, unused **1**
- `legal_reviews`: total **3**
- `delivery_logs`: total **0** rows in this DB snapshot

Latest reservoir rows:
- `(id=5, topic='Smoke Test', is_used=0, html_length=1829)`
- `(id=4, topic='General', is_used=1, html_length=1851)`

Latest legal reviews:
- `(id=3, topic='Smoke Test', status='approved', auto_approved=1)`
- `(id=2, topic='General', status='approved', auto_approved=1)`

### Operational interpretation

- The content generation path is alive (reservoir + legal entries exist).
- Delivery observability is weak in this environment snapshot (no delivery_log rows yet).
- Since legal is auto-approved, compliance is logged but not truly gated.
- Because catch-all mock is active, some admin actions can look successful while doing nothing real.

**Conclusion:** Not “totally wild,” but **partially uncontrolled in observability and endpoint truthfulness**.

---

## 5) Screenshot Autopsy (the image you sent)

Observed in screenshot:
- Hero image appears but overall output still feels repetitive/odd
- Text block includes signs of fallback-style formatting behavior
- Dossier/source section present, but aesthetics/semantic quality still inconsistent

Most likely causes (ranked):
1. **Fallback path engagement** (AI output not consistently controlling final narrative)
2. **Stale or recycled reservoir content** for some runs/issues
3. **Mixed source quality from RSS + scrape** leading to noisy body text
4. **Link/junk artifacts from upstream source text** despite sanitizer improvements

Not likely cause:
- pure syntax/runtime crash (compile is clean)

---

## 6) Frameworks & Systems in Play

### Backend stack
1. Flask (`app.py`)
2. SQLite (`empire_customers.db`)
3. Optional: Resend SDK (email send), Google Generative AI SDK
4. Optional scraping libs: `feedparser`, `newspaper3k`, `BeautifulSoup`
5. Sanitization: `bleach` + HTML cleanup

### Data flow stack
1. Topic selection (subscriber/admin/default)
2. RSS pull (Google News search feed)
3. Scrape + summary merge
4. AI branch (if flag/env valid) OR raw/sanitize branch
5. Reservoir persist
6. Delivery trigger + logging path

---

## 7) Function Inventory (Labeled)

## F-100 Generation Layer
- `generate_article_batch(topic="General")`
  - Pulls RSS, scrapes content, selects hero image, routes to AI or sanitizer

- `the_gold_sieve(raw_paragraphs)`
  - Selective sentence extraction helper

## F-200 Curation / Formatting
- `run_ai_task(arg1, arg2=None, top_image=None, ...)`
  - AI call wrapper + fallback behavior

- `sanitize_article_html(article_text, top_image=None)`
  - Final defensive formatting/sanitization

## F-300 Reservoir + Delivery
- `seed_reservoir_if_empty(topic)`
  - Inserts generated HTML into `content_reservoir`

- `_enqueue_trial_activation(payload)`
  - Background activation path, fetches/seeds content, attempts send

- `delivery_agent_send(target_email, subject, html_content)`
  - Delivery function (SDK/HTTP/sim path depending on env)

## F-400 Admin / Control APIs
- `api_admin_system_status()`
  - Returns health + AI flags + counts

- `toggle_ai_engine()` (`/api/admin/engine/ai-toggle`)
  - Enables/disables AI feature flag

- `api_admin_force_fill_reservoir()`
  - Force generation path

- `api_purge_reservoir()`
  - Destructive reservoir wipe endpoint

- `api_cron_trigger()`
  - Manual ignition endpoint

- `api_catch_all(subpath)`
  - Mock success fallback for unknown `/api/*`

---

## 8) Variable/Control Map (Number System)

- **V-01** `HAS_GENAI` → SDK presence capability
- **V-02** `is_ai_enabled()` → runtime feature-flag state (true/false)
- **V-03** `hero_image` → selected visual asset URL
- **V-04** `master_dossier_text` → merged source corpus
- **V-05** `master_hero_image` → locked lead hero for dossier
- **V-06** `clean_html` → final curated/sanitized HTML fragment
- **V-07** `content_reservoir.is_used` → controls reuse vs fresh generation
- **V-08** `legal_reviews.auto_approved` → compliance gate looseness indicator
- **V-09** `delivery_logs` schema rows → delivery observability reliability

---

## 9) Org-Chart Style System Map

```text
O-00 USER / ADMIN INPUT
  ├─ O-10 Topic Source
  │   ├─ O-11 Subscriber topic_preference
  │   ├─ O-12 Admin force-fill topic
  │   └─ O-13 Default "General"
  │
  ├─ O-20 Content Intake
  │   ├─ O-21 RSS fetch (Google News)
  │   ├─ O-22 Scrape parse (newspaper/bs4)
  │   └─ O-23 Summary + body merge
  │
  ├─ O-30 Curation Engine
  │   ├─ O-31 AI branch (HAS_GENAI + ai_enabled)
  │   └─ O-32 Raw/sanitize fallback branch
  │
  ├─ O-40 Persistence
  │   ├─ O-41 content_reservoir insert
  │   └─ O-42 legal_reviews insert
  │
  ├─ O-50 Delivery
  │   ├─ O-51 activation enqueue
  │   ├─ O-52 send attempt
  │   └─ O-53 logging/audit row updates
  │
  └─ O-60 Admin Control Surface
      ├─ O-61 system-status
      ├─ O-62 AI toggle
      ├─ O-63 ignition / force-fill / purge
      └─ O-64 catch-all mock masking
```

---

## 10) “What restore and why?”

Restore commit (`f82aa43`) was used as a **sync anchor** after heavy iterative welds, to re-establish a known baseline in `main` before further changes. In practical terms:
- It did not create new feature logic by itself.
- It stabilized branch state/history so subsequent operations could continue from a predictable point.

---

## 11) Final Checklist

- [x] Reviewed last 10 chat-operation trajectory
- [x] Verified what changed vs did not change
- [x] Verified compile status
- [x] Verified pytest status (with root-cause evidence)
- [x] Audited delivery ops and DB reality
- [x] Analyzed screenshot in context of pipeline behavior
- [x] Produced function list + variable map + org chart
- [x] Explained restore rationale
- [x] Generated separate dated+timestamped report file

---

## Final Conclusion

You are **not imagining it**: changes happened, but visible output can still look “same-ish” because the unresolved pieces are not only code—they are **runtime path selection, stale reservoir reuse, and weak delivery/test observability**.

So the honest state is:
- Core engine exists and runs,
- but governance/verification around it is still not tight enough to guarantee consistently premium output every run.
