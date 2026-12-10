"""
Blueprint: bridge_rail — the STAGED Stripe fallback rail ("bridge rail").

James's bridge ruling (2026-12-09 20:51 ET, refined 20:57 ET): if Square's
recurring doesn't work, run the cycle on a fallback rail at small volume and
reconfigure when quantity justifies it. Built DARK and left inert: every route
fails closed unless BRIDGE_RAIL=on AND the Stripe configuration is complete.
While the flag is off this blueprint cannot create a checkout, cannot book a
payment, and cannot charge anyone. The retired /api/create-checkout-session
endpoint in app.py is untouched — the bridge lives on its own paths.

Square-Collects posture (house rule, 2026-12-08): Stripe-hosted Checkout only.
Card data goes from the customer straight to Stripe; the house receives
name/email + payment STATUS + Stripe linkage IDs — the same posture and the
same book the Square Bridge writes (revenue_ledger + subscribers):

  invoice.paid / invoice.payment_succeeded  -> ledger 'paid' (source='stripe') + promote plan
  invoice.payment_failed                    -> ledger 'failed' + subscriber 'past_due'
  customer.subscription.deleted / .updated(canceled)
                                            -> internal cancellation (who/when/why audit)
  charge.refunded (full refund)             -> ledger 'refunded' + entitlement ended

Idempotent via (transaction_id, status), mirroring blueprints/billing.py.
Trial: 3-day, no card collected upfront (Checkout payment_method_collection
'if_required' + trial_period_days=3) — matches the tiers of record:
Starter $2.99/mo · Standard $9.99/mo · Premium $19.99/mo (price IDs come from
env: STRIPE_PRICE_STARTER / STRIPE_PRICE_STANDARD / STRIPE_PRICE_PREMIUM).

Register: app.register_blueprint(bridge_bp)
"""
from flask import Blueprint, request, jsonify
import os
import json
import logging

bridge_bp = Blueprint("bridge_rail", __name__)
logger = logging.getLogger('silvius.bridge_rail')

_PLANS = {
    "starter": ("Starter", "STRIPE_PRICE_STARTER"),
    "standard": ("Standard", "STRIPE_PRICE_STANDARD"),
    "premium": ("Premium", "STRIPE_PRICE_PREMIUM"),
}
_COLUMNS_READY = False


# ---------- configuration / dark gate ----------
def _flag_on():
    return os.environ.get("BRIDGE_RAIL", "off").strip().lower() == "on"


def _secret_key():
    return os.environ.get("STRIPE_SECRET_KEY", "").strip()


def _key_mode():
    key = _secret_key()
    if key.startswith(("sk_test_", "rk_test_")):
        return "test"
    if key.startswith(("sk_live_", "rk_live_")):
        return "live"
    return None


def _prices_configured():
    return all(os.environ.get(env_name, "").strip() for _, env_name in _PLANS.values())


def rail_enabled():
    """The rail can move money only when ALL of these hold. Default: dark."""
    return bool(_flag_on() and _secret_key() and _key_mode() and _prices_configured())


def _dark_response():
    return jsonify({
        "ok": False,
        "error": "bridge_rail_dark",
        "rail": "stripe-bridge",
        "detail": "Bridge rail is staged dark (BRIDGE_RAIL=off or Stripe config incomplete). Square is the live rail.",
    }), 503


def _stripe():
    """Lazy SDK import so app boot never depends on the stripe package."""
    import stripe
    stripe.api_key = _secret_key()
    return stripe


def _ensure_columns():
    """Additive Stripe linkage columns (same pattern as the Square columns)."""
    global _COLUMNS_READY
    if _COLUMNS_READY:
        return
    from db import execute_sql
    for col in ("stripe_customer_id TEXT", "stripe_subscription_id TEXT"):
        try:
            execute_sql(f"ALTER TABLE subscribers ADD COLUMN {col}", commit=True)
        except Exception:
            pass  # column already exists
    _COLUMNS_READY = True


# ---------- book writes (same book as the Square Bridge) ----------
def _write_ledger_stripe(sub_id, email, amount, status, tx_id):
    from db import execute_sql, scalar
    if tx_id:
        dup = scalar("SELECT COUNT(1) FROM revenue_ledger WHERE transaction_id = ? AND status = ?",
                     (tx_id, status))
        if dup and int(dup) > 0:
            logger.info(f"[BRIDGE] Duplicate ledger row tx={tx_id} status={status} — idempotent skip")
            return False
    execute_sql(
        "INSERT INTO revenue_ledger (subscriber_id, customer_email, amount, status, transaction_id, source, created_at) VALUES (?, ?, ?, ?, ?, 'stripe', datetime('now'))",
        (sub_id, email, float(amount or 0), status, tx_id),
        commit=True,
    )
    return True


def _resolve_subscriber(email, stripe_customer_id, stripe_subscription_id, invoice_id):
    from db import fetch_one
    _ensure_columns()
    if email:
        sub = fetch_one("SELECT * FROM subscribers WHERE email = ?", (email.lower(),))
        if sub:
            return sub
    if stripe_customer_id:
        sub = fetch_one("SELECT * FROM subscribers WHERE stripe_customer_id = ?", (stripe_customer_id,))
        if sub:
            return sub
    if stripe_subscription_id:
        sub = fetch_one("SELECT * FROM subscribers WHERE stripe_subscription_id = ?", (stripe_subscription_id,))
        if sub:
            return sub
    if invoice_id:
        row = fetch_one("SELECT subscriber_id FROM revenue_ledger WHERE transaction_id = ? AND subscriber_id IS NOT NULL ORDER BY id DESC", (invoice_id,))
        if row:
            sid = row["subscriber_id"] if isinstance(row, dict) else row[0]
            if sid:
                return fetch_one("SELECT * FROM subscribers WHERE id = ?", (sid,))
    return None


def _link_stripe_ids(sub_id, stripe_customer_id, stripe_subscription_id):
    from db import execute_sql
    _ensure_columns()
    if stripe_customer_id:
        execute_sql("UPDATE subscribers SET stripe_customer_id = COALESCE(stripe_customer_id, ?) WHERE id = ?",
                    (stripe_customer_id, sub_id), commit=True)
    if stripe_subscription_id:
        execute_sql("UPDATE subscribers SET stripe_subscription_id = COALESCE(stripe_subscription_id, ?) WHERE id = ?",
                    (stripe_subscription_id, sub_id), commit=True)


def _obj_get(obj, key, default=None):
    """Stripe SDK objects and plain dicts both answer to .get / getattr."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


# ---------- routes ----------
@bridge_bp.route("/api/bridge/health", methods=["GET"])
def bridge_health():
    return jsonify({
        "ok": True,
        "rail": "stripe-bridge",
        "enabled": rail_enabled(),
        "flag": "on" if _flag_on() else "off",
        "mode": _key_mode(),
        "prices_configured": _prices_configured(),
        "webhook": "/webhook/stripe-bridge",
        "webhook_secret_configured": bool(os.environ.get("STRIPE_BRIDGE_WEBHOOK_SECRET")),
        "checkout": "/api/bridge/create-checkout-session",
    }), 200


@bridge_bp.route("/api/bridge/create-checkout-session", methods=["POST"])
def bridge_create_checkout_session():
    """Create a Stripe-hosted Checkout session for one paid tier.
    DARK unless the rail is enabled — fails closed with 503."""
    if not rail_enabled():
        return _dark_response()
    data = request.get_json(silent=True) or {}
    plan_key = str(data.get("plan") or "").strip().lower()
    email = str(data.get("email") or "").strip().lower()
    if plan_key not in _PLANS:
        return jsonify({"ok": False, "error": "unknown_plan", "plans": sorted(_PLANS)}), 400
    if not email or "@" not in email:
        return jsonify({"ok": False, "error": "email_required"}), 400
    plan_name, price_env = _PLANS[plan_key]
    price_id = os.environ.get(price_env, "").strip()
    base = os.environ.get("BRIDGE_BASE_URL", "https://silvius.world").rstrip("/")
    success_url = os.environ.get("BRIDGE_SUCCESS_URL", f"{base}/sales-v2?bridge=success")
    cancel_url = os.environ.get("BRIDGE_CANCEL_URL", f"{base}/sales-v2?bridge=cancelled")
    try:
        stripe = _stripe()
        session = stripe.checkout.Session.create(
            mode="subscription",
            line_items=[{"price": price_id, "quantity": 1}],
            # 3-day no-card trial: with a trial, 'if_required' collects a
            # payment method only if the merchant requires one — we don't.
            payment_method_collection="if_required",
            subscription_data={
                "trial_period_days": 3,
                "metadata": {"plan": plan_name, "source": "bridge-rail"},
            },
            customer_email=email,
            success_url=success_url,
            cancel_url=cancel_url,
            metadata={"plan": plan_name, "source": "bridge-rail", "email": email},
        )
        logger.info(f"[BRIDGE] Checkout session created plan={plan_name} email={email} mode={_key_mode()}")
        return jsonify({"ok": True, "rail": "stripe-bridge", "plan": plan_name,
                        "session_id": _obj_get(session, "id"), "url": _obj_get(session, "url")}), 200
    except Exception as e:
        logger.exception(f"[BRIDGE] checkout session failed: {e}")
        return jsonify({"ok": False, "error": "stripe_session_failed", "detail": str(e)[:200]}), 502


@bridge_bp.route("/webhook/stripe-bridge", methods=["POST"])
def webhook_stripe_bridge():
    """Stripe webhook for the bridge rail — event-routed into the same book
    the Square Bridge writes. FAIL-CLOSED: dark rail or bad signature => reject."""
    if not rail_enabled():
        return _dark_response()
    wh_secret = os.environ.get("STRIPE_BRIDGE_WEBHOOK_SECRET", "").strip()
    if not wh_secret:
        logger.warning("[BRIDGE] webhook called but STRIPE_BRIDGE_WEBHOOK_SECRET is not configured — rejected (fail-closed)")
        return jsonify({"ok": False, "error": "webhook_not_configured"}), 503
    raw = request.get_data() or b""
    sig = request.headers.get("Stripe-Signature", "")
    if not sig:
        logger.warning("[BRIDGE] webhook missing Stripe-Signature header — rejected")
        return jsonify({"ok": False, "error": "missing_signature"}), 401
    try:
        stripe = _stripe()
        event = stripe.Webhook.construct_event(raw, sig, wh_secret)
    except Exception as e:
        logger.warning(f"[BRIDGE] signature verification failed: {e} — rejected")
        return jsonify({"ok": False, "error": "bad_signature"}), 400

    event_type = _obj_get(event, "type") or "unknown"
    event_obj = _obj_get(_obj_get(event, "data", {}), "object", {}) or {}
    try:
        from db import execute_sql, fetch_one
        from blueprints.billing import _promote, _record_cancellation

        # --- INVOICE events: the payment yes/no of record ---
        if event_type in ("invoice.paid", "invoice.payment_succeeded", "invoice.payment_failed"):
            invoice_id = _obj_get(event_obj, "id")
            customer_id = _obj_get(event_obj, "customer")
            subscription_id = _obj_get(event_obj, "subscription")
            email = (_obj_get(event_obj, "customer_email") or "").strip().lower() or None
            amount = None
            cents = _obj_get(event_obj, "amount_paid") if event_type != "invoice.payment_failed" else _obj_get(event_obj, "amount_due")
            if cents is not None:
                try:
                    amount = float(cents) / 100.0
                except Exception:
                    amount = None
            sub = _resolve_subscriber(email, customer_id, subscription_id, invoice_id)
            sub_id = (sub["id"] if isinstance(sub, dict) else sub[0]) if sub else None
            sub_email = email or ((sub["email"] if isinstance(sub, dict) else None) if sub else None)

            if event_type == "invoice.payment_failed":
                _write_ledger_stripe(sub_id, sub_email, amount, "failed", invoice_id)
                if sub_id:
                    _link_stripe_ids(sub_id, customer_id, subscription_id)
                if sub and (sub["status"] if isinstance(sub, dict) else None) != 'cancelled':
                    execute_sql("UPDATE subscribers SET status='past_due', past_due_since=COALESCE(past_due_since, datetime('now')) WHERE id = ?", (sub_id,), commit=True)
                # Dunning loop (Desk A, 2026-12-10): same recovery
                # sequence as the Square leg. Inert by default.
                try:
                    import dunning as _bd
                    from db import get_connection as _bd_conn
                    _bc = _bd_conn()
                    try:
                        _bd.start_case(_bc, email=sub_email,
                                       subscriber_id=sub_id,
                                       payment_id=invoice_id,
                                       event_id=invoice_id,
                                       source='stripe-bridge')
                    finally:
                        _bc.close()
                except Exception:
                    pass
                logger.info(f"[BRIDGE] Stripe invoice FAILED invoice={invoice_id} email={sub_email} — marked past_due")
                return jsonify({"ok": True, "routed": "payment_failed", "invoice": invoice_id}), 200

            # paid
            if not sub and email:
                try:
                    execute_sql("INSERT OR IGNORE INTO subscribers (email, plan, status, join_date) VALUES (?, 'Standard', 'active', datetime('now'))", (email,), commit=True)
                    sub = fetch_one("SELECT * FROM subscribers WHERE email = ?", (email,))
                    sub_id = sub["id"] if isinstance(sub, dict) else (sub[0] if sub else None)
                except Exception:
                    sub_id = None
            if not email and not sub:
                logger.info(f"[BRIDGE] Stripe {event_type} no email — logged only")
                return jsonify({"ok": True, "noted": True, "event": event_type}), 200
            _write_ledger_stripe(sub_id, sub_email, amount, "paid", invoice_id)
            if sub_id:
                _link_stripe_ids(sub_id, customer_id, subscription_id)
                _promote(sub_id, amount)
                try:
                    import dunning as _bd2
                    from db import get_connection as _bd_conn2
                    _bc2 = _bd_conn2()
                    try:
                        _bd2.resolve_for_subscriber(
                            _bc2, subscriber_id=sub_id, email=sub_email)
                    finally:
                        _bc2.close()
                except Exception:
                    pass
            logger.info(f"[BRIDGE] Stripe paid {sub_email} ${amount if amount is not None else 0:.2f} invoice={invoice_id}")
            return jsonify({"ok": True, "routed": "paid", "email": sub_email, "amount": amount, "invoice": invoice_id}), 200

        # --- SUBSCRIPTION lifecycle: cancellations land in the same audit book ---
        if event_type.startswith("customer.subscription."):
            subscription_id = _obj_get(event_obj, "id")
            customer_id = _obj_get(event_obj, "customer")
            status = (_obj_get(event_obj, "status") or "").lower()
            sub = _resolve_subscriber(None, customer_id, subscription_id, None)
            if sub:
                sub_id = sub["id"] if isinstance(sub, dict) else sub[0]
                _link_stripe_ids(sub_id, customer_id, subscription_id)
                if event_type == "customer.subscription.deleted" or status in ("canceled", "cancelled"):
                    _record_cancellation(sub, "stripe-subscription", "stripe_subscription_cancelled", "stripe-bridge-webhook")
                    logger.info(f"[BRIDGE] Stripe subscription cancelled sub={subscription_id} — entitlement revoked")
                    return jsonify({"ok": True, "routed": "cancelled", "subscription": subscription_id}), 200
                if status == "active":
                    execute_sql("UPDATE subscribers SET status='active', past_due_since=NULL WHERE id = ? AND status != 'cancelled'", (sub_id,), commit=True)
            logger.info(f"[BRIDGE] Stripe subscription {event_type} status={status} — noted")
            return jsonify({"ok": True, "noted": True, "event": event_type}), 200

        # --- CHECKOUT completion: linkage only (payment books on invoice.paid) ---
        if event_type == "checkout.session.completed":
            email = (_obj_get(event_obj, "customer_email") or "").strip().lower() or None
            customer_id = _obj_get(event_obj, "customer")
            subscription_id = _obj_get(event_obj, "subscription")
            sub = _resolve_subscriber(email, customer_id, subscription_id, None)
            if sub:
                _link_stripe_ids(sub["id"] if isinstance(sub, dict) else sub[0], customer_id, subscription_id)
            logger.info(f"[BRIDGE] Stripe checkout completed email={email} sub={subscription_id} — ids linked")
            return jsonify({"ok": True, "routed": "checkout_completed", "email": email}), 200

        # --- REFUND branch (full refund ends entitlement, same as Square) ---
        if event_type == "charge.refunded":
            amount_cents = _obj_get(event_obj, "amount_refunded")
            total_cents = _obj_get(event_obj, "amount")
            payment_intent = _obj_get(event_obj, "payment_intent")
            customer_id = _obj_get(event_obj, "customer")
            if amount_cents is not None and total_cents is not None and int(amount_cents) >= int(total_cents):
                sub = _resolve_subscriber(None, customer_id, None, payment_intent)
                sub_id = (sub["id"] if isinstance(sub, dict) else sub[0]) if sub else None
                sub_email = (sub["email"] if isinstance(sub, dict) else None) if sub else None
                amount = float(amount_cents) / 100.0
                _write_ledger_stripe(sub_id, sub_email, amount, "refunded", payment_intent or _obj_get(event_obj, "id"))
                if sub:
                    execute_sql("UPDATE subscribers SET period_ends_at=datetime('now') WHERE id = ?", (sub_id,), commit=True)
                    _record_cancellation(sub, "stripe-refund", "refund", "stripe-bridge-webhook")
                logger.info(f"[BRIDGE] Stripe full refund pi={payment_intent} — entitlement ended")
                return jsonify({"ok": True, "routed": "refunded", "payment_intent": payment_intent}), 200
            logger.info("[BRIDGE] Stripe partial refund — noted, entitlement unchanged")
            return jsonify({"ok": True, "noted": True, "event": event_type}), 200

        logger.info(f"[BRIDGE] Stripe webhook {event_type} — noted, no ledger write")
        return jsonify({"ok": True, "noted": True, "event": event_type}), 200
    except Exception as e:
        logger.exception(f"[BRIDGE] Stripe webhook failed: {e}")
        return jsonify({"ok": False, "error": str(e)[:200]}), 500


@bridge_bp.route("/api/admin/bridge/cancel", methods=["POST"])
def api_admin_bridge_cancel():
    """Bridge-side cancel: internal cancel (same audit book) + cancel the
    Stripe subscription so the member is not charged again. Admin-keyed with
    the same contract as /api/admin/subscriber/cancel (401 without the key).
    When the rail is dark there is no Stripe subscription to cancel, so this
    degrades to the internal cancel alone and says so."""
    admin_key = os.environ.get("ADMIN_API_KEY", "").strip()
    if not admin_key:
        return jsonify({"error": "ADMIN_API_KEY not configured"}), 503
    if request.headers.get("X-Admin-Key", "") != admin_key:
        return jsonify({"error": "unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    email = str(data.get("email") or "").strip().lower()
    reason = str(data.get("reason") or "admin_cancel").strip()[:200]
    cancelled_by = str(data.get("cancelled_by") or "admin").strip()[:100]
    if not email:
        return jsonify({"ok": False, "error": "email_required"}), 400
    try:
        from db import fetch_one, execute_sql
        _ensure_columns()
        sub = fetch_one("SELECT * FROM subscribers WHERE email = ?", (email,))
        if not sub:
            return jsonify({"ok": False, "error": "subscriber not found"}), 404
        stripe_cancelled = False
        stripe_note = "rail dark — internal cancel only"
        stripe_sub_id = sub.get("stripe_subscription_id") if isinstance(sub, dict) else None
        if rail_enabled() and stripe_sub_id:
            stripe = _stripe()
            stripe.Subscription.cancel(stripe_sub_id)
            stripe_cancelled = True
            stripe_note = f"stripe subscription {stripe_sub_id} cancelled"
        if sub.get("status") != 'cancelled':
            from blueprints.billing import _record_cancellation
            _record_cancellation(sub, cancelled_by, reason, "admin-bridge")
        logger.info(f"[BRIDGE] admin cancel {email} by {cancelled_by} ({reason}); {stripe_note}")
        return jsonify({"ok": True, "email": email, "status": "cancelled",
                        "stripe_cancelled": stripe_cancelled, "note": stripe_note}), 200
    except Exception as e:
        logger.exception(f"[BRIDGE] admin cancel failed: {e}")
        return jsonify({"ok": False, "error": str(e)[:200]}), 500
