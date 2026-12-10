# BRIDGE RAIL RUNBOOK — the staged Stripe fallback (DARK until flipped)

**What this is:** James's bridge ruling (2026-12-09 20:51 ET, refined 20:57): if Square's
recurring doesn't work, run the cycle on a fallback rail at small volume and reconfigure
when quantity justifies it. The rail is **built and staged dark** — `BRIDGE_RAIL=off` is
the default, and while dark it cannot create a checkout, book a payment, or charge anyone.

**Code:** `blueprints/bridge_rail.py` (registered in app.py beside the billing blueprint) ·
**Config:** `.env.example` § Bridge rail · **Lab proof:** `tests/test_bridge_rail_lab.py` (22/22).

## The shape of it
- Stripe-hosted Checkout only — the card goes from the customer straight to Stripe
  (Square-Collects posture: the house holds name + email + payment STATUS + Stripe IDs).
- Tiers of record: Starter $2.99/mo · Standard $9.99/mo · Premium $19.99/mo,
  3-day no-card trial (Checkout `payment_method_collection=if_required` + `trial_period_days=3`),
  1-click cancel (every email footer + `/api/admin/bridge/cancel`).
- Webhook `/webhook/stripe-bridge` writes the SAME book the Square Bridge writes:
  `invoice.paid` → ledger `paid` (source `stripe`) + plan promoted ·
  `invoice.payment_failed` → ledger `failed` + member `past_due` (never written `paid`) ·
  `customer.subscription.deleted` → internal cancellation with who/when/why audit ·
  full `charge.refunded` → ledger `refunded` + entitlement ended. Idempotent per invoice.

## Running the monthly cycle BY HAND (small volume, per the bridge ruling)
At a handful of members the cycle is a checklist, not a system:
1. **Watch the book, not the dashboard.** The Receipt Window already reads
   `/api/admin/stats/square`; bridge payments land in the same `revenue_ledger`
   with `source='stripe'` — a member is paid-up iff their latest bridge row is `paid`.
2. **Failed payment:** the webhook marks the member `past_due` automatically
   (grace = `PAST_DUE_GRACE_DAYS`, default 7, same as Square). Staff send the
   dunning note from the support desk; no auto-retry promises are made to the member.
3. **Cancel a member (internal side):** `POST /api/admin/bridge/cancel`
   with the `X-Admin-Key` header and `{"email": ..., "reason": ..., "cancelled_by": ...}`.
   It cancels the Stripe subscription AND writes the internal cancellation audit row.
   (The plain `/api/admin/subscriber/cancel` remains the house-side-only cancel.)
4. **Refunds are James's click** (house law: no AI refunds) — in the Stripe dashboard;
   the `charge.refunded` webhook then ends the entitlement in the book on its own.
5. **Reconcile weekly:** Stripe dashboard payouts vs `revenue_ledger` rows
   `source='stripe'` — count, amounts, statuses. Any mismatch is an RD2 line the same day.
6. **Tax stays ours on this rail** (RJ-397): Stripe direct does not absorb VAT/GST —
   lexy's per-region gates apply exactly as they do to a Square-direct sale.

## FLIP PROCEDURE (dark → live) — only on James's word or Square's refusal/stall
1. **James** connects Stripe: https://agent.meta.ai/connectors/connect/stripe (OAuth, his hands).
2. **James** (dashboard) or staff with his approval (connector): create the account's
   products/prices — Starter $2.99/mo, Standard $9.99/mo, Premium $19.99/mo (monthly recurring).
3. **James** supplies the keys (Secure Vault / Render env, never chat):
   `STRIPE_SECRET_KEY` (TEST key first), `STRIPE_PRICE_STARTER/STANDARD/PREMIUM`.
4. Register the webhook in Stripe: endpoint `https://silvius.world/webhook/stripe-bridge`,
   events `invoice.paid`, `invoice.payment_failed`, `customer.subscription.deleted`,
   `customer.subscription.updated`, `checkout.session.completed`, `charge.refunded`;
   put its signing secret in Render env as `STRIPE_BRIDGE_WEBHOOK_SECRET`.
5. **Test-mode rehearsal on the deployed build:** flip `BRIDGE_RAIL=on` with TEST keys,
   run one Robert test signup → pay with Stripe's test card → verify the ledger row,
   the promotion, a failed-payment `past_due`, and a cancel — the full chain, lab rules.
6. **James's flip word** → swap in the LIVE key, keep `BRIDGE_RAIL=on`, redeploy.
   Square stays the primary rail in every customer-facing link until James says otherwise;
   the bridge opens only the doors he names.
7. **Un-flip:** set `BRIDGE_RAIL=off` + redeploy. Every bridge route fails closed again;
   existing Stripe subscriptions keep billing at Stripe (cancel them there if intended).

## While dark — what "staged" guarantees
- `/api/bridge/create-checkout-session` → 503 `bridge_rail_dark`.
- `/webhook/stripe-bridge` → 503 `bridge_rail_dark` (and fail-closed on bad signature when lit).
- `/api/create-checkout-session` (the retired Stripe path) → unchanged 410.
- Square webhook, sales surfaces, and the free/trial path are byte-for-byte untouched.
