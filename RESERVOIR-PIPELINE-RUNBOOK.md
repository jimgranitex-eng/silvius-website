# RESERVOIR PIPELINE — RUNBOOK (Fix-it-all Desk C, 2026-12-10)

## State of the pipeline (what stocks what, today)

| Cell input | Source | Class | Automation state |
|---|---|---|---|
| Live news (all topics) | `v2_engine.build_premium_dossier*` (RSS + publisher scrape at generation) and `app.seed_reservoir_if_empty` / `generate_article_batch` | live-sourced at ingestion | **Semi-automated**: generation runs inside the app stack; there is no standalone scheduled stocking job. The beat only triggers `seed_reservoir_if_empty` when a claim comes back empty — and under CC-6 a claim also comes back empty when all banked stock is stale, so the seed trigger now fires in that case too, but seeding a *topic* only helps if the generator produces fresh rows for it. |
| Evergreen fallback | `refill_tank.py` (offline templated generator) | **INVENTED** (`invented-refill`) | Automated-capable: `reservoir_pipeline.py --apply-evergreen-refill` banks marked rows. Free/trial + labelled use only; paid tiers exclude it at claim and at the send gate. |
| Timeless features | `populate_stockpile.py` (AI-written "Timeless Tidbits") | **INVENTED** (`invented-stockpile`) | Manual only (needs an AI API key — $ spend gate; never run by this desk). Pieces are marker-stamped at insert. |
| Depth / burn / cover | `reservoir_pipeline.py` (this runbook's tool) + discovery monitor D-04b | — | Read-only census + refill plan; D-04b alarms in the 6-hourly discovery check Desk E scheduled. |

## Daily operating loop

1. Run `python3 reservoir_pipeline.py <book>` — read per-cell: unused, **fresh** (inside the 7-day CC-6 cap), burn/day, days-of-cover, refill need, refill source.
2. Run the discovery check (or read its 6-hourly output): D-04b ALARM = fresh cover < 3 days on a cell with subscribers; WARN = < 7 days.
3. For a news cell in ALARM/WARN: run a **live generation** pass in the app stack (v2_engine / seed path) for that topic. Never substitute refill_tank stock for a news cell — it is invented class and paid claims will refuse it anyway.
4. For evergreen/free cells only: `reservoir_pipeline.py <book> --apply-evergreen-refill` banks marked evergreen rows.
5. Re-run the pipeline tool; the cell's fresh count and cover must move. If live generation produced no fresh rows, that is a generator failure — file RD2, do not lower the age cap to make the number look better.

## Hard rules

- Nothing in the reservoir is ever deleted by the pipeline (James's call only). Stale/invented rows stay banked, labelled by class and age.
- The age cap (7 days, `reservoir_policy.NEWS_AGE_DAYS`) and cover thresholds (alarm 3d / warn 7d, discovery D-04b) are house parameters — change them in exactly one place each.
- Claims are topic-keyed in every beat copy (no language filter exists in the claim path) — language cells are a stocking dimension, not a claim dimension. Any future per-language claim must add the filter to `reservoir_policy.claim_one` callers together.
