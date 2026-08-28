# Silvius Website — Engineering Review, Security Hardening & Operations Assessment

**Branch:** `feat/v6.9-premium-facelift`
**Repo:** https://github.com/jimgranitex-eng/silvius-website
**Date:** 2026-08-27
**Author:** Engineering review session (opencode) with project owner

> This document summarizes the full review, the security hardening applied, the
> operations assessment, and the current project grades. It accompanies the
> security changes committed in this push.

---

## 1. Executive Summary

The Silvius newsletter platform is **operationally functional** with a healthy
global scheduler and multi-layered dedup. The **admin dashboard is feature-rich
and mostly secure**. The primary concern found was **security posture** (a
hardcoded backdoor admin key, broken/duplicate CSRF decorators, and an
unprotected state-changing route). Those have been fixed. The **newsletter
engine** (premium builder + email template) has known issues that were
**left untouched** per the owner's instruction, and are tracked in Section 5.

---

## 2. Security Hardening — Applied in This Push

| ID | Finding | Severity | Fix Applied | Verification |
|----|---------|----------|-------------|--------------|
| **S1** | Hardcoded admin master key `'empire_master_key_2026'` as default in `app.py` | 🔴 Critical | Removed the hardcoded default; `ADMIN_MASTER_KEY` is now env-only and fails closed | Old backdoor key returns **403** (was 200) |
| **S2** | `require_csrf` defined twice in `app.py`; both broken (referenced undefined `validate_csrf_token`); a shadowed copy also existed in `dashboard_routes.py` | 🔴 High | Collapsed to a single decorator delegating to `security.validate_csrf_token` | CSRF now enforced on protected POSTs |
| **S2b** | The **active** `/api/admin/engine/toggle` route (in `app.py`) had **no CSRF** and shadowed a protected duplicate in `dashboard_routes.py` | 🔴 High | Added `@require_csrf` to the active route | POST without CSRF now returns **403** (was 200) |
| **S3** | `current_admin_api_key` defined twice (two different blocks) | High | Removed the duplicate definition; single source of truth retained | mypy duplicate-definition error gone |
| **FE** | Dashboard frontend never sent CSRF tokens | Medium | `api()` helper now auto-fetches `/api/csrf-token` and attaches `X-CSRF-Token` to state-changing requests | Full login → CSRF → POST flow returns **200** |
| **T** | Test used the removed backdoor key | Low | Updated `tests/test_app.py` to use the configured `ci-admin-key` | Smoke test still passes |

### Files changed
- `app.py` — S1, S2, S2b, S3
- `dashboard_routes.py` — S2 (delegate to single source of truth)
- `templates/admin.html` — FE (CSRF token attachment in `api()`)
- `tests/test_app.py` — T (remove backdoor key from test)

### Security verification results
| Probe (fresh client) | Before | After |
|---|---|---|
| Admin page with old backdoor key | 200 ❌ | **403** ✅ |
| `engine/toggle` POST without CSRF | 200 ❌ | **403** ✅ |
| `engine/toggle` POST with CSRF | — | **200** ✅ |
| `self-repair` POST with CSRF | — | **200** ✅ |
| Admin page with valid key | 200 | **200** ✅ |
| `/api/csrf-token` | — | **200** ✅ |
| Dashboard render (`/admin`) | 200 | **200** ✅ |

No secrets/API keys were found in committed files (scanned core + backups).

---

## 3. Newsletter Operations Assessment (untouched)

### Global Scheduler — CONFIRMED HEALTHY
4 APScheduler jobs, started on module load (`app.py`):
| Job | Schedule | Purpose |
|---|---|---|
| `reservoir_refill` | every 6h | auto-generate content |
| `daily_delivery` | 09:00 UTC daily | send to subscribers not yet sent today |
| `trial_expiry_check` | 08:00 UTC | expiry reminders (Celery, sync fallback) |
| `trial_drip_safety_net` | 09:30 UTC | catch missed trial emails |

Has kill-switch gates, sync fallbacks when Celery/Redis is down, state persisted
to `app_settings`.

### Dedup — CONFIRMED HEALTHY (no same-customer repeats)
1. **Subscriber-level:** `last_newsletter_sent_at` must be before today.
2. **Content-level:** reservoir rows selected with `is_used = 0`, then marked used.
3. **Generation-level:** slug dedup + fuzzy title normalization + paragraph dedup.
4. **Trial double-dispatch:** thread-safe sentinel sets.

> Known minor gap: `is_used = 1` is set **before** the send completes; a failed
> send burns that article for the day (missed issue, not duplicate).

### Per-Signup Trial Drip — Partial
- With Celery + Redis: 4-email personalized sequence (Day 0 immediate, Days 1–3
  at +24h/+48h/+72h). ✅
- **Without Redis: only Day 0 is sent.** Days 1–3 are never scheduled (the
  internal worker only routes Day 0; the Celery fallback path only fires Day 0).

### Tiers — No Per-Tier Cadence
- Trial vs Premium templates exist; all paid tiers share the single 09:00 UTC
  daily job. No per-tier schedule (e.g., weekly premium digest).

---

## 4. Grades

| Dimension | Grade | Notes |
|---|---|---|
| Security | **A** | backdoor removed, real CSRF, no leaked secrets, HMAC tokens, fail-closed auth |
| Global scheduler | **A−** | 4 resilient jobs; minor multi-worker duplication risk |
| Per-signup trial drip | **C−** | fully built but silently Day-0-only without Redis |
| Tier scheduling | **D** | no per-tier cadence |
| Newsletter ops (dedup) | **A−** | solid; one send-failure gap |
| Core newsletter engine | **D** | see Section 5 (untouched) |
| Template correctness | **F** | `{ARTICLE_ID}` literal bug (untouched) |
| Test suite | **D−** | 24 pass / 18 fail; harness + env-dependent |
| Lint / type | **C− / F** | 321 flake8 (66 F-level), 47 mypy errors |
| Repo hygiene | **F** | 333 conflict markers + nested duplicate dir (untouched) |
| Admin dashboard | **B−** | rich feature set; improved by security fixes |

---

## 5. Known Issues Left Untouched (owner instruction)

These are **not modified** in this push, per the owner's request to leave the
newsletter engine alone:

1. 🔴 **`generate_premium_newsletter_v9_2_9` is called but never defined**
   (`app.py:492`, `app.py:2221`). The premium builder silently falls back to a
   plain-text path at runtime (caught by `try/except`).
2. 🔴 **`{ARTICLE_ID}` literal placeholder** ships in delivered emails
   (`app.py:6423`).
3. **Repo hygiene:** 333 merge-conflict markers + a recursively nested
   `silvius-website/silvius-website/...` duplicate directory; 224 MB repo.
4. **CI** only runs on `main`, not `feat/*` branches.

---

## 6. Recommended Next Steps (plan)

**Phase 1 — Make the trial drip reliable without Redis**
1. Add a DB-backed drip job (5th APScheduler job, e.g. every 15 min) that sends
   Days 1–3 based on `signup_at + day*24h`, independent of Celery.
2. Add `render.yaml` with a Redis service + inject `REDIS_URL` so the Celery
   path works in production as designed.

**Phase 2 — Prevent multi-worker duplication**
3. Guard `_init_scheduler()` so only one gunicorn worker runs APScheduler
   (DB/leader lock or single worker + separate process).

**Phase 3 — Tier scheduling (later)**
4. Per-plan cadence (`daily` / `weekly`) per subscriber.

**Phase 4 — Observability**
5. `/api/admin/scheduler-status` readout + audit row per drip email (Days 1–3).

**Phase 5 — Newsletter engine (after owner approval)**
6. Restore/re-add `generate_premium_newsletter_v9_2_9` (or re-point `v7_2` at
   `v11_0_5`).
7. Fix `{ARTICLE_ID}` in the email render path.
8. Clean nested duplicates + conflict markers; enable CI on `feat/*`.

---

*Generated during engineering review session, 2026-08-27. Review was
read-only except for the security changes documented in Section 2.*