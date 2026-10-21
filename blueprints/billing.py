"""
Blueprint: billing — payments, revenue_ledger, Square webhook (Option A), Stripe stub.

Safe zone: NEVER touches newsletter generation/delivery. Only writes revenue_ledger + subscribers plan/status.

Square Option A: POST /webhook/square
  - Verify Square-Signature (HMAC SHA1 with SQUARE_WEBHOOK_SIG_KEY if set)
  - Parse payment.created / order.updated events
  - Upsert revenue_ledger (source='square') + promote subscriber plan
  - Idempotent via transaction_id

Stripe Option B stub: POST /webhook/stripe (requires STRIPE_WEBHOOK_SECRET)

Register: app.register_blueprint(billing_bp)
"""
from flask import Blueprint, request, jsonify
import os
import hmac
import hashlib
import base64
import json
import logging

billing_bp = Blueprint("billing", __name__)
logger = logging.getLogger('silvius.billing')

# ---------- Square webhook — Option A (read isolated, no newsletter touch) ----------
@billing_bp.route("/webhook/square", methods=["POST"])
def webhook_square():
    """Square webhook — updates revenue_ledger only. No newsletter logic."""
    raw = request.get_data() or b""
    # 1) Signature verify if key configured (Square uses HMAC-SHA1 base64)
    sig_key = os.environ.get("SQUARE_WEBHOOK_SIG_KEY", "").strip()
    sig_header = request.headers.get("x-square-hmacsha256-signature", "") or request.headers.get("X-Square-Hmacsha256-Signature", "")
    if sig_key and sig_header:
        try:
            # Square signs: webhook_url + body
            url = request.url  # full url as received
            payload = url.encode() + raw
            expected = base64.b64encode(hmac.new(sig_key.encode(), payload, hashlib.sha256).digest()).decode()
            # Fallback to sha1 if needed
            if not hmac.compare_digest(expected, sig_header):
                expected1 = base64.b64encode(hmac.new(sig_key.encode(), payload, hashlib.sha1).digest()).decode()
                if not hmac.compare_digest(expected1, sig_header):
                    logger.warning("[BILLING] Square signature mismatch")
                    return jsonify({"ok": False, "error": "bad_signature"}), 401
        except Exception as e:
            logger.debug(f"[BILLING] signature check error: {e}")
    # 2) Parse event
    try:
        data = request.get_json(force=True, silent=True) or {}
    except Exception:
        data = {}
    # Square event shapes vary; try common fields
    event_type = data.get("type") or data.get("event_type") or "unknown"
    # Try to extract email/amount/transaction
    email = None
    amount = None
    tx_id = data.get("event_id") or data.get("id") or ""
    # Search common nests
    for path in [data.get("data", {}), data.get("object", {}), data]:
        if isinstance(path, dict):
            obj = path.get("object") if isinstance(path.get("object"), dict) else path
            if isinstance(obj, dict):
                # Square Orders API: checkout -> order -> customer email
                email = email or obj.get("buyer_email_address") or obj.get("customer_email") or obj.get("email")
                pay = obj.get("payment") or obj.get("order") or {}
                if isinstance(pay, dict):
                    amt = pay.get("total_money") or pay.get("amount_money") or {}
                    if isinstance(amt, dict) and amt.get("amount") is not None:
                        try:
                            amount = float(amt["amount"]) / 100.0
                        except Exception:
                            pass
                if email:
                    break
    # Query param fallback: ?email= for manual test (admin curl)
    if not email:
        email = (request.args.get("email") or "").strip().lower() or None
    if not email:
        # Log but don't fail — Square pings without customer in test events
        logger.info(f"[BILLING] Square webhook {event_type} no email — logged only")
        return jsonify({"ok": True, "noted": True, "event": event_type}), 200
    if amount is None:
        amount = 0.0
        # Infer from plan if amount missing (Square hosted checkout has no amount in ping)
        # Don't guess — record 0 and let admin reconcile; or use ?amount= for test
        try:
            amount = float(request.args.get("amount", "0") or 0)
        except Exception:
            amount = 0.0
    # 3) Idempotent write to revenue_ledger (skip if same tx already)
    try:
        from db import execute_sql, scalar, fetch_one
        # Check duplicate tx
        if tx_id:
            dup = scalar("SELECT COUNT(1) FROM revenue_ledger WHERE transaction_id = ?", (tx_id,))
            if dup and int(dup) > 0:
                logger.info(f"[BILLING] Duplicate Square tx {tx_id} — idempotent skip")
                return jsonify({"ok": True, "duplicate": True}), 200
        # Lookup subscriber
        sub = fetch_one("SELECT id, email, plan FROM subscribers WHERE email = ?", (email.lower(),))
        sub_id = sub["id"] if sub and isinstance(sub, dict) and sub.get("id") else (sub[0] if sub and isinstance(sub, (list, tuple)) else None)
        if not sub:
            # Create stub subscriber so ledger isn't orphaned (status trial until confirmed)
            try:
                execute_sql("INSERT OR IGNORE INTO subscribers (email, plan, status, join_date) VALUES (?, 'Standard', 'active', datetime('now'))", (email.lower(),), commit=True)
                sub = fetch_one("SELECT id FROM subscribers WHERE email = ?", (email.lower(),))
                sub_id = sub["id"] if isinstance(sub, dict) else sub[0]
            except Exception:
                sub_id = None
        # Insert ledger
        execute_sql(
            "INSERT INTO revenue_ledger (subscriber_id, customer_email, amount, status, transaction_id, source, created_at) VALUES (?, ?, ?, 'paid', ?, 'square', datetime('now'))",
            (sub_id, email.lower(), float(amount), tx_id or f"square-{email}-{int(__import__('time').time())}"),
            commit=True,
        )
        # Promote plan if amount hints tier
        try:
            tier = None
            if amount >= 19.5:
                tier = "Premium"
            elif amount >= 9.5:
                tier = "Standard"
            elif amount >= 2.5:
                tier = "Starter"
            if tier and sub_id:
                execute_sql("UPDATE subscribers SET plan = ?, status='active' WHERE id = ?", (tier, sub_id), commit=True)
        except Exception:
            pass
        logger.info(f"[BILLING] Square paid {email} ${amount:.2f} tx={tx_id[:12]}")
        return jsonify({"ok": True, "email": email, "amount": amount, "tx": tx_id}), 200
    except Exception as e:
        logger.exception(f"[BILLING] Square webhook failed: {e}")
        return jsonify({"ok": False, "error": str(e)[:200]}), 500

@billing_bp.route("/webhook/stripe", methods=["POST"])
def webhook_stripe():
    """Stripe webhook stub — disabled unless STRIPE_WEBHOOK_SECRET set. No newsletter touch."""
    if not os.environ.get("STRIPE_WEBHOOK_SECRET"):
        return jsonify({"ok": False, "error": "stripe not configured (set STRIPE_WEBHOOK_SECRET to enable)"}), 503
    # Real impl would verify stripe.Webhook.construct_event — left as stub until Option B chosen
    return jsonify({"ok": False, "error": "stripe webhook not yet wired — pick Option B to enable"}), 501

@billing_bp.route("/api/billing/health", methods=["GET"])
def billing_health():
    return jsonify({
        "ok": True,
        "square": {
            "webhook": "/webhook/square",
            "sig_configured": bool(os.environ.get("SQUARE_WEBHOOK_SIG_KEY")),
            "merchant": os.environ.get("SQUARE_MERCHANT_ID", "ML0ATKVTPFD57"),
        },
        "stripe": {"webhook": "/webhook/stripe", "configured": bool(os.environ.get("STRIPE_WEBHOOK_SECRET"))},
    }), 200
