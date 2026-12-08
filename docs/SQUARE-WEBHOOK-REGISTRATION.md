# SQUARE WEBHOOK REGISTRATION — sitting instructions (sync fix A1)

**Status: PREPARED, NOT DONE.** Registering the webhook subscription happens inside
James's own Square account. No staff login was attempted and none of the steps below
were executed by staff. This document exists so the sitting takes minutes.

## Why

Since the 2026-12-08 sync fix, `POST /webhook/square` is the machine's only ear for
Square money events (payment success/failure, subscription cancel, refund, dispute).
It is **fail-closed**: with no signature key configured it rejects everything (503),
and it rejects unsigned/badly-signed calls (401). Until the subscription below is
registered and its key is in the deployment env, Square events cannot reach the
machine — that is deliberate, not a fault.

## The sitting (Square Developer Console — James's hands)

1. Sign in to the **Square Developer Console** (developer.squareup.com) with the
   account that owns the Silvius application (merchant `ML0ATKVTPFD57`,
   FARLAND AND SON INC.).
2. Open the application → **Webhooks** → **Subscriptions** → **Add subscription**.
3. **URL:** `https://silvius.world/webhook/square`
4. **API version:** the current Subscriptions/Payments API version offered by the
   console (leave the console default if unsure — record what it shows).
5. **Events — subscribe to exactly these:**
   - `subscription.created`
   - `subscription.updated`
   - `invoice.payment_made`
   - `invoice.published`
   - `payment.created`
   - `payment.updated`
   - `order.created`
   - `order.updated`
   - `refund.created`
   - `refund.updated`
   - `dispute.created`
   - `dispute.state.updated`
   (Do NOT subscribe to `dispute.state.changed` — deprecated by Square.)
6. Save. Open the new subscription and copy its **Signature Key**.
7. Put that key in the deployment environment as `SQUARE_WEBHOOK_SIG_KEY`
   (Render dashboard → service `silvius-website` → Environment) and redeploy.
   The same value goes in any local `.env` used for testing.
8. **Prove it:** in the console, use **Send test event** for `payment.updated`;
   then check the machine: `GET /api/billing/health` shows
   `"sig_configured": true`, and the test event is answered 200 by the endpoint
   (a test ping with no customer email is answered `noted` — that is a pass).

## Also confirm in the same sitting (exam §6 — not verifiable from the repo)

- The **Starter Membership item** ($2.99) has a subscription plan / billing cadence
  attached in Square, or is a one-off item — record which.
- Square-side **dunning/retry settings** for subscriptions and invoices.
- The `SQUARE_ACCESS_TOKEN` in config is read by no code — consider scoping or
  revoking it in the console (Square-Collects posture: hold nothing beyond need).

## After the sitting

Staff verify from the surface: health read (`sig_configured: true`), one signed
test event per class exercised against the deployed endpoint, and the first real
event's ledger row read back. Until then the sync layer's live state is
**READY, NOT WIRED**.
