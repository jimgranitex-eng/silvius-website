"""
Blueprint: billing — payments, revenue_ledger, Square webhook (Option A), Stripe stub.

Safe zone: NEVER touches newsletter generation/delivery. Only writes revenue_ledger + subscribers plan/status.

Square Option A: POST /webhook/square
  - FAIL-CLOSED (sync fix 2026-12-08, exam B3): SQUARE_WEBHOOK_SIG_KEY must be configured
    and the Square signature must verify, or the request is rejected. The old
    ?email= / ?amount= unauthenticated query fallbacks are DELETED.
  - EVENT ROUTER (sync fix 2026-12-08, exam B1): the handler branches on the event type
    it parses — a failure, a cancellation, or a refund is no longer written as 'paid'.
      * invoice.payment_made / successful payment.*  -> ledger 'paid' + promote plan
      * payment.updated with status FAILED            -> ledger 'failed' + subscriber 'past_due'
      * subscription.created                          -> link Square IDs (+ 'active' if ACTIVE)
      * subscription.updated                          -> mirror status (ACTIVE->active, CANCELED->cancelled)
      * refund.created / refund.updated (completed)   -> ledger 'refunded' + period end + entitlement revoked
      * dispute.created                               -> ledger 'dispute_open' (tracked by disputed payment_id)
      * dispute.state.updated                         -> WON: 'dispute_won' · LOST/ACCEPTED: 'dispute_lost' + entitlement revoked
        (dispute.state.changed is DEPRECATED by Square and is not used.)
  - Linkage (exam B2): square_customer_id / square_subscription_id are stored on the
    subscriber whenever Square sends them — name+email+Square-IDs is the Square-Collects
    posture; no card data is ever received or stored here.
  - Idempotent via (transaction_id, status).

Stripe Option B stub: POST /webhook/stripe (requires STRIPE_WEBHOOK_SECRET) — the Stripe
checkout endpoint itself was retired from the paid path (exam A2); Square hosted links
are the only rail.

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

_SUCCESS_PAYMENT_STATUSES = {"APPROVED", "COMPLETED"}
_REFUND_DONE_STATUSES = {"APPROVED", "COMPLETED", "SUCCESS"}
_DISPUTE_OPEN_STATES = {"INQUIRY_EVIDENCE_REQUIRED", "INQUIRY_PROCESSING", "INQUIRY_CLOSED",
                        "EVIDENCE_REQUIRED", "PROCESSING"}


# ---------- payload helpers ----------
def _walk(node):
    """Yield every dict in a nested payload."""
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _first_key(data, keys):
    for d in _walk(data):
        for k in keys:
            v = d.get(k)
            if v:
                return v
    return None


def _extract_amount(data):
    """Amount in dollars from THE event object itself — never a walk of
    the whole payload (Fix Wave 2, L-6): the payment object's
    amount_money/total_money; a refund object's amount_money; an
    invoice's payment-request computed totals; or an amount_money
    sitting directly on the event object. An unrelated nested figure
    elsewhere in the payload (a line item, a tip) must not set the
    tier or the booked amount. None when the object carries none."""
    obj = _event_object(data)
    for holder_name in ("payment", "refund"):
        holder = obj.get(holder_name)
        if isinstance(holder, dict):
            for k in ("amount_money", "total_money"):
                amt = holder.get(k)
                if isinstance(amt, dict) and amt.get("amount") is not None:
                    try:
                        return float(amt["amount"]) / 100.0
                    except Exception:
                        pass
    invoice = obj.get("invoice")
    if isinstance(invoice, dict):
        for req in (invoice.get("payment_requests") or []):
            if isinstance(req, dict):
                for k in ("computed_amount_money", "amount_money"):
                    amt = req.get(k)
                    if isinstance(amt, dict) and amt.get("amount") is not None:
                        try:
                            return float(amt["amount"]) / 100.0
                        except Exception:
                            pass
    amt = obj.get("amount_money")
    if isinstance(amt, dict) and amt.get("amount") is not None:
        try:
            return float(amt["amount"]) / 100.0
        except Exception:
            pass
    return None


def _event_object(data):
    obj = data.get("data", {}).get("object", {}) if isinstance(data.get("data"), dict) else {}
    return obj if isinstance(obj, dict) else {}


def _resolve_subscriber(email, square_customer_id, square_subscription_id, payment_id):
    """Resolve a subscriber row by email, then Square linkage IDs, then a prior
    ledger row carrying the payment_id (the refund/dispute join). Returns dict or None."""
    from db import fetch_one
    if email:
        sub = fetch_one("SELECT * FROM subscribers WHERE email = ?", (email.lower(),))
        if sub:
            return sub
    if square_customer_id:
        sub = fetch_one("SELECT * FROM subscribers WHERE square_customer_id = ?", (square_customer_id,))
        if sub:
            return sub
    if square_subscription_id:
        sub = fetch_one("SELECT * FROM subscribers WHERE square_subscription_id = ?", (square_subscription_id,))
        if sub:
            return sub
    if payment_id:
        row = fetch_one("SELECT subscriber_id FROM revenue_ledger WHERE transaction_id = ? AND subscriber_id IS NOT NULL ORDER BY id DESC", (payment_id,))
        if row:
            sid = row["subscriber_id"] if isinstance(row, dict) else row[0]
            if sid:
                return fetch_one("SELECT * FROM subscribers WHERE id = ?", (sid,))
    return None


def _write_ledger(sub_id, email, amount, status, tx_id):
    from db import execute_sql, scalar
    if tx_id:
        dup = scalar("SELECT COUNT(1) FROM revenue_ledger WHERE transaction_id = ? AND status = ?",
                     (tx_id, status))
        if dup and int(dup) > 0:
            logger.info(f"[BILLING] Duplicate ledger row tx={tx_id} status={status} — idempotent skip")
            return False
    execute_sql(
        "INSERT INTO revenue_ledger (subscriber_id, customer_email, amount, status, transaction_id, source, created_at) VALUES (?, ?, ?, ?, ?, 'square', datetime('now'))",
        (sub_id, email, float(amount or 0), status, tx_id),
        commit=True,
    )
    return True


def _record_cancellation(sub, by, reason, source):
    """The write that makes 'cancelled' reachable: status + audit row (who/when/why)."""
    from db import execute_sql
    execute_sql(
        "UPDATE subscribers SET status='cancelled', cancelled_at=datetime('now'), cancel_reason=? WHERE id = ?",
        (reason, sub["id"] if isinstance(sub, dict) else sub[0]),
        commit=True,
    )
    execute_sql(
        "INSERT INTO subscriber_cancellations (subscriber_id, email, cancelled_by, reason, source) VALUES (?, ?, ?, ?, ?)",
        (sub["id"] if isinstance(sub, dict) else sub[0],
         sub["email"] if isinstance(sub, dict) else None, by, reason, source),
        commit=True,
    )


def _link_square_ids(sub_id, square_customer_id, square_subscription_id):
    from db import execute_sql
    if square_customer_id:
        execute_sql("UPDATE subscribers SET square_customer_id = COALESCE(square_customer_id, ?) WHERE id = ?",
                    (square_customer_id, sub_id), commit=True)
    if square_subscription_id:
        execute_sql("UPDATE subscribers SET square_subscription_id = COALESCE(square_subscription_id, ?) WHERE id = ?",
                    (square_subscription_id, sub_id), commit=True)


def _tier_for_amount(amount):
    """The tier an amount actually buys (F-2: tier is bound to the
    amount paid, nothing else). None when the amount buys no tier —
    including amount=None."""
    if amount is None:
        return None
    if amount >= 19.5:
        return "Premium"
    if amount >= 9.5:
        return "Standard"
    if amount >= 2.5:
        return "Starter"
    return None


def _promote(sub_id, amount):
    """Promote on a completed payment. Fix Wave 2 (F-1 + L-5):
      - promotion CLEARS trial_expires_at — a payer promoted out of a
        trial must not stay invisible to both delivery beats, which
        exclude rows whose trial date has passed;
      - a payment whose amount buys NO tier (amount=None included)
        never activates anyone: the money is noted in the ledger,
        the subscriber row is left exactly as it was."""
    tier = _tier_for_amount(amount)
    if tier and sub_id:
        from db import execute_sql
        execute_sql("UPDATE subscribers SET plan = ?, status='active', trial_expires_at=NULL, past_due_since=NULL WHERE id = ?",
                    (tier, sub_id), commit=True)
    elif sub_id:
        logger.info(f"[BILLING] payment for sub={sub_id} amount={amount} buys no tier — noted, not promoted")


def _mk_transition(transaction_id, state):
    """Money-keeping recognition state move (MK-1, Fix Wave 2) —
    bookkeeping only, best-effort: a recognition failure never
    breaks the webhook."""
    if not transaction_id:
        return
    try:
        import money_recognition as _mk
        from db import get_connection as _mk_conn_fn
        _c = _mk_conn_fn()
        try:
            _mk.set_state(_c, transaction_id, state)
        finally:
            _c.close()
    except Exception as _mk_e:
        logger.debug(f"[BILLING] recognition transition failed: {_mk_e}")


# ---------- Square webhook — Option A ----------
@billing_bp.route("/webhook/square", methods=["POST"])
def webhook_square():
    """Square webhook — event-routed sync into revenue_ledger + subscribers. No newsletter logic."""
    raw = request.get_data() or b""
    # 1) Signature verify — FAIL-CLOSED (exam B3). No key configured or no/bad
    #    signature => reject. There is no unauthenticated path into the ledger.
    sig_key = os.environ.get("SQUARE_WEBHOOK_SIG_KEY", "").strip()
    if not sig_key:
        logger.warning("[BILLING] Square webhook called but SQUARE_WEBHOOK_SIG_KEY is not configured — rejected (fail-closed)")
        return jsonify({"ok": False, "error": "webhook_not_configured"}), 503
    sig_header = request.headers.get("x-square-hmacsha256-signature", "") or request.headers.get("X-Square-Hmacsha256-Signature", "")
    if not sig_header:
        logger.warning("[BILLING] Square webhook missing signature header — rejected")
        return jsonify({"ok": False, "error": "missing_signature"}), 401
    try:
        # Square signs: webhook_url + body
        payload = request.url.encode() + raw
        expected = base64.b64encode(hmac.new(sig_key.encode(), payload, hashlib.sha256).digest()).decode()
        if not hmac.compare_digest(expected, sig_header):
            expected1 = base64.b64encode(hmac.new(sig_key.encode(), payload, hashlib.sha1).digest()).decode()
            if not hmac.compare_digest(expected1, sig_header):
                logger.warning("[BILLING] Square signature mismatch — rejected")
                return jsonify({"ok": False, "error": "bad_signature"}), 401
    except Exception as e:
        logger.warning(f"[BILLING] signature check error: {e} — rejected")
        return jsonify({"ok": False, "error": "signature_check_failed"}), 401

    # 2) Parse event
    try:
        data = request.get_json(force=True, silent=True) or {}
    except Exception:
        data = {}
    event_type = data.get("type") or data.get("event_type") or "unknown"
    event_id = data.get("event_id") or ""
    obj = _event_object(data)

    email = _first_key(data, ["buyer_email_address", "email_address", "customer_email", "email"])
    email = email.strip().lower() if isinstance(email, str) and email else None
    amount = _extract_amount(data)
    square_customer_id = _first_key(data, ["customer_id"])
    square_subscription_id = None
    payment_status = None
    payment_id = None

    # Event-family objects
    payment = obj.get("payment") if isinstance(obj.get("payment"), dict) else None
    subscription = obj.get("subscription") if isinstance(obj.get("subscription"), dict) else None
    refund = obj.get("refund") if isinstance(obj.get("refund"), dict) else None
    dispute = obj.get("dispute") if isinstance(obj.get("dispute"), dict) else None
    invoice = obj.get("invoice") if isinstance(obj.get("invoice"), dict) else None

    if payment:
        payment_status = (payment.get("status") or "").upper()
        payment_id = payment.get("id")
    if subscription:
        square_subscription_id = subscription.get("id") or square_subscription_id
        square_customer_id = subscription.get("customer_id") or square_customer_id
    if invoice:
        square_subscription_id = invoice.get("subscription_id") or square_subscription_id
        # Fix Wave 2 (L-6): an invoice event's money is identified by
        # the payment id inside the invoice's payments[] — resolve it
        # here so invoice.payment_made and the payment.* event for the
        # SAME money share one ledger key and book exactly once.
        if not payment_id:
            for _inv_pay in (invoice.get("payments") or []):
                if isinstance(_inv_pay, dict) and _inv_pay.get("payment_id"):
                    payment_id = _inv_pay["payment_id"]
                    break
    if refund:
        payment_id = refund.get("payment_id") or payment_id
    dispute_payment_id = None
    dispute_state = None
    dispute_id = None
    if dispute:
        dispute_id = dispute.get("dispute_id") or dispute.get("id")
        dispute_state = (dispute.get("status") or "").upper()
        dp = dispute.get("disputed_payment") if isinstance(dispute.get("disputed_payment"), dict) else {}
        dispute_payment_id = dp.get("payment_id")
        if amount is None:
            amount = _extract_amount(dispute)

    # Dead-letter log (Fix-It-All Desk A, 2026-12-10): every verified,
    # parsed event is RECEIVED-logged here and PROCESS-marked at its
    # routing outcome, so webhook_deadletter.sweep can find the ones
    # that arrived but never landed. Best-effort: logging never
    # breaks the webhook.
    try:
        import webhook_deadletter as _dl
        from db import get_connection as _dl_conn_fn
        _dl_conn = _dl_conn_fn()
        try:
            _dl.record_received(_dl_conn, 'square', event_id,
                                event_type)
        finally:
            _dl_conn.close()
    except Exception:
        pass

    def _dl_mark(status, detail=None):
        try:
            import webhook_deadletter as _dl2
            from db import get_connection as _dl_conn_fn2
            _c = _dl_conn_fn2()
            try:
                _dl2.mark_processed(_c, 'square', event_id, event_type,
                                    status=status, detail=detail)
            finally:
                _c.close()
        except Exception:
            pass

    try:
        from db import execute_sql, fetch_one
        sub = _resolve_subscriber(email, square_customer_id, square_subscription_id,
                                   payment_id or dispute_payment_id)
        sub_id = (sub["id"] if isinstance(sub, dict) else sub[0]) if sub else None
        sub_email = email or ((sub["email"] if isinstance(sub, dict) else None) if sub else None)

        # --- DISPUTE branch (chargebacks; tracked by disputed_payment.payment_id) ---
        if event_type.startswith("dispute."):
            tx = dispute_payment_id or payment_id or dispute_id or event_id
            if event_type == "dispute.created" or (event_type == "dispute.state.updated" and dispute_state in _DISPUTE_OPEN_STATES):
                _write_ledger(sub_id, sub_email, amount, "dispute_open", tx)
                _mk_transition(tx, "disputed")
                _dl_mark('routed', 'dispute_open')
                logger.info(f"[BILLING] Square dispute OPEN id={dispute_id} payment={tx} state={dispute_state}")
                return jsonify({"ok": True, "routed": "dispute_open", "dispute_id": dispute_id, "payment_id": tx}), 200
            if event_type == "dispute.state.updated" and dispute_state == "WON":
                _write_ledger(sub_id, sub_email, amount, "dispute_won", tx)
                _mk_transition(tx, "held")
                _dl_mark('routed', 'dispute_won')
                logger.info(f"[BILLING] Square dispute WON id={dispute_id} payment={tx}")
                return jsonify({"ok": True, "routed": "dispute_won", "dispute_id": dispute_id}), 200
            if event_type == "dispute.state.updated" and dispute_state in ("LOST", "ACCEPTED"):
                _write_ledger(sub_id, sub_email, amount, "dispute_lost", tx)
                _mk_transition(tx, "charged-back")
                # --- PASS dispute (2026-12-10 build): a lost
                # dispute on a PASS payment ends the pass and stamps
                # closed-to-service; a subscription the customer also
                # holds is NOT cancelled by a pass dispute.
                _pass_dp = False
                try:
                    import passes as _passes_dp
                    from db import get_connection as _pd_fn
                    _pdc = _pd_fn()
                    try:
                        _prow_dp = _passes_dp.find_by_tx(_pdc, tx)
                        if _prow_dp:
                            _pass_dp = _passes_dp.apply_dispute_lost(_pdc, _prow_dp)
                    finally:
                        _pdc.close()
                except Exception as _pd_e:
                    logger.warning(f"[BILLING] pass dispute handling failed: {_pd_e}")
                if _pass_dp:
                    if sub and (sub["status"] if isinstance(sub, dict) else None) == 'pass':
                        _record_cancellation(sub, "square-dispute", f"chargeback_{dispute_state.lower()}", "square-webhook")
                    _dl_mark('routed', 'dispute_lost_pass')
                    logger.info(f"[BILLING] Square dispute {dispute_state} on PASS payment={tx} — pass ended, customer closed to further service")
                    return jsonify({"ok": True, "routed": "dispute_lost_pass", "dispute_id": dispute_id}), 200
                if sub:
                    _record_cancellation(sub, "square-dispute", f"chargeback_{dispute_state.lower()}", "square-webhook")
                _dl_mark('routed', 'dispute_lost')
                logger.info(f"[BILLING] Square dispute {dispute_state} id={dispute_id} payment={tx} — entitlement revoked")
                return jsonify({"ok": True, "routed": "dispute_lost", "dispute_id": dispute_id}), 200
            _dl_mark('noted', f'dispute {dispute_state}')
            logger.info(f"[BILLING] Square dispute event {event_type} state={dispute_state} — noted")
            return jsonify({"ok": True, "noted": True, "event": event_type}), 200

        # --- REFUND branch ---
        if event_type.startswith("refund."):
            rstatus = ((refund or {}).get("status") or "").upper()
            if rstatus in _REFUND_DONE_STATUSES:
                _write_ledger(sub_id, sub_email, amount, "refunded", payment_id or event_id)
                _mk_transition(payment_id or event_id, "refunded")
                # Fix Wave 2 (L-7b): only a FULL refund ends the
                # entitlement. A partial refund books its ledger row
                # and is surfaced — it never silently cancels the
                # subscriber. When either amount is unknown the
                # historic behaviour (cancel) is kept, because the
                # refund cannot be proven partial.
                _paid_row = fetch_one(
                    "SELECT amount FROM revenue_ledger WHERE transaction_id = ? AND status = 'paid' ORDER BY id DESC",
                    (payment_id,)) if payment_id else None
                _paid_amt = None
                if _paid_row is not None:
                    try:
                        _paid_amt = float(_paid_row["amount"] if isinstance(_paid_row, dict) else _paid_row[0])
                    except Exception:
                        _paid_amt = None
                _is_partial = (_paid_amt is not None and amount is not None
                               and amount < _paid_amt - 0.005)
                if _is_partial:
                    _dl_mark('routed', 'refunded_partial')
                    logger.info(f"[BILLING] Square PARTIAL refund ${amount:.2f} of ${ _paid_amt:.2f} payment={payment_id} — booked, entitlement KEPT (no silent cancel)")
                    return jsonify({"ok": True, "routed": "refunded_partial", "payment_id": payment_id}), 200
                # --- PASS refund (2026-12-10 build): a full refund
                # of a PASS payment ends the pass entitlement and
                # stamps the customer closed to further service
                # (passes.apply_refund). It must NOT cancel a
                # subscription the customer also holds; only a
                # pass-only holder's row leaves the beat.
                _pass_rf = False
                if payment_id:
                    try:
                        import passes as _passes_rf
                        from db import get_connection as _pr_fn
                        _prc = _pr_fn()
                        try:
                            _prow = _passes_rf.find_by_tx(_prc, payment_id)
                            if _prow:
                                _pass_rf = _passes_rf.apply_refund(_prc, _prow)
                        finally:
                            _prc.close()
                    except Exception as _pr_e:
                        logger.warning(f"[BILLING] pass refund handling failed: {_pr_e}")
                if _pass_rf:
                    if sub and (sub["status"] if isinstance(sub, dict) else None) == 'pass':
                        _record_cancellation(sub, "square-refund", "pass_refund", "square-webhook")
                    _dl_mark('routed', 'refunded_pass')
                    logger.info(f"[BILLING] Square refund of PASS payment={payment_id} — pass entitlement ended, customer closed to further service")
                    return jsonify({"ok": True, "routed": "refunded_pass", "payment_id": payment_id}), 200
                if sub:
                    execute_sql("UPDATE subscribers SET period_ends_at=datetime('now') WHERE id = ?", (sub_id,), commit=True)
                    _record_cancellation(sub, "square-refund", "refund", "square-webhook")
                _dl_mark('routed', 'refunded')
                logger.info(f"[BILLING] Square refund completed payment={payment_id} — entitlement ended")
                return jsonify({"ok": True, "routed": "refunded", "payment_id": payment_id}), 200
            _dl_mark('noted', f'refund {rstatus}')
            logger.info(f"[BILLING] Square refund event {event_type} status={rstatus} — noted")
            return jsonify({"ok": True, "noted": True, "event": event_type}), 200

        # --- SUBSCRIPTION branch ---
        if event_type.startswith("subscription.") and subscription is not None:
            sstatus = (subscription.get("status") or "").upper()
            if sub:
                _link_square_ids(sub_id, square_customer_id, square_subscription_id)
                if sstatus == "ACTIVE":
                    # F-1 (second site): an ACTIVE subscription also
                    # clears any stale trial expiry, same as _promote.
                    execute_sql("UPDATE subscribers SET status='active', trial_expires_at=NULL, past_due_since=NULL WHERE id = ? AND status != 'cancelled'", (sub_id,), commit=True)
                elif sstatus in ("CANCELED", "CANCELLED"):
                    _record_cancellation(sub, "square-subscription", "square_subscription_cancelled", "square-webhook")
            _dl_mark('routed', 'subscription')
            logger.info(f"[BILLING] Square subscription {event_type} status={sstatus} sub={square_subscription_id}")
            return jsonify({"ok": True, "routed": "subscription", "status": sstatus}), 200

        # --- FAILED PAYMENT branch (the inversion fix: failure is never 'paid') ---
        if payment is not None and payment_status == "FAILED":
            _write_ledger(sub_id, sub_email, amount, "failed", payment_id or event_id)
            if sub_id:
                _link_square_ids(sub_id, square_customer_id, square_subscription_id)
            if sub and (sub["status"] if isinstance(sub, dict) else None) != 'cancelled':
                execute_sql("UPDATE subscribers SET status='past_due', past_due_since=COALESCE(past_due_since, datetime('now')) WHERE id = ?", (sub_id,), commit=True)
            # Dunning loop (Desk A, 2026-12-10): the failure now OPENS
            # the recovery sequence (immediate/day-3/day-7 + ticket
            # only after exhaustion) instead of ending in silence.
            # Inert by default (DUNNING_EXECUTION_ENABLED off =
            # simulated sends). Best-effort: never breaks the webhook.
            try:
                import dunning as _dunning
                from db import get_connection as _d_conn_fn
                _dc = _d_conn_fn()
                try:
                    _dunning.start_case(
                        _dc, email=sub_email, subscriber_id=sub_id,
                        payment_id=payment_id or event_id,
                        event_id=event_id, source='square')
                finally:
                    _dc.close()
            except Exception as _d_e:
                logger.warning(f"[BILLING] dunning start failed: {_d_e}")
            _dl_mark('routed', 'payment_failed')
            logger.info(f"[BILLING] Square payment FAILED payment={payment_id} email={sub_email} — marked past_due")
            return jsonify({"ok": True, "routed": "payment_failed", "payment_id": payment_id}), 200

        # --- SUCCESS branch ---
        # Fix Wave 2 (L-4): success is ONLY a completed-payment event —
        # invoice.payment_made, or a payment object in an APPROVED /
        # COMPLETED state. order.created / order.updated are order
        # lifecycle notices, not money: they no longer book or promote.
        is_success = (
            event_type == "invoice.payment_made"
            or (payment is not None and payment_status in _SUCCESS_PAYMENT_STATUSES)
        )
        if is_success:
            # --- One-time PASS branch (2026-12-10 build) ---------
            # A pass payment is a plain payment — never an invoice,
            # never a subscription — priced exactly at a pass price
            # (passes.match_purchase fails closed otherwise). It is
            # handled HERE, before the stub/promotion path: it
            # creates NO subscription, books under MK-1 like any
            # charge, and the pass entitlement (passes.py) is what
            # the beat reads.
            _pass_match = None
            _granted = None
            if sub_email and amount is not None:
                try:
                    import passes as _passes_wh
                    from db import get_connection as _pw_fn
                    _pwc = _pw_fn()
                    try:
                        _pass_match = _passes_wh.match_purchase(
                            _pwc, sub_email, amount,
                            has_subscription=(subscription is not None
                                              or bool(square_subscription_id)
                                              or bool(payment and payment.get('subscription_id'))),
                            has_invoice=(invoice is not None
                                         or bool(payment and payment.get('invoice_id'))))
                        if _pass_match:
                            _granted = _passes_wh.grant_pass(
                                _pwc, sub_email, _pass_match['kind'],
                                amount, payment_id or event_id,
                                square_customer_id=square_customer_id)
                    finally:
                        _pwc.close()
                except Exception as _pw_e:
                    logger.warning(f"[BILLING] pass match/grant failed: {_pw_e}")
                    _pass_match = None
            if _pass_match:
                tx = payment_id or event_id or f"square-{sub_email}"
                _gsub_id = _granted['subscriber_id'] if _granted else sub_id
                _booked = _write_ledger(_gsub_id, sub_email, amount, "paid", tx)
                if _booked:
                    try:
                        import money_recognition as _mk_pass
                        from db import get_connection as _mkp_fn
                        _mkp = _mkp_fn()
                        try:
                            _mk_pass.record_charge(
                                _mkp, transaction_id=tx, amount=amount,
                                email=sub_email, subscriber_id=_gsub_id)
                        finally:
                            _mkp.close()
                    except Exception as _mkp_e:
                        logger.debug(f'[BILLING] MK-1 pass charge book failed: {_mkp_e}')
                if _granted and _granted.get('created'):
                    # The confirmation email carries the agreement
                    # text — the durable-medium contract copy (and
                    # Canada's emailed contract, Study 1 variant 2).
                    try:
                        import passes as _passes_cf
                        from delivery import delivery_agent_send as _cf_send
                        _cf_send(
                            sub_email,
                            f"Your {_granted['tier']} pass — the agreement, for your records",
                            _passes_cf.confirmation_email_html(_granted),
                            article_id=None)
                    except Exception as _cf_e:
                        logger.debug(f'[BILLING] pass confirmation email failed: {_cf_e}')
                _dl_mark('routed', 'pass_paid')
                return jsonify({
                    "ok": True, "routed": "pass_paid",
                    "kind": _pass_match['kind'], "payment_id": payment_id,
                    "duplicate": bool(_granted and not _granted.get('created')),
                }), 200
            if not sub and email:
                # Fix Wave 2 (L-5/F-2): a stub is created ONLY at the
                # tier the amount actually buys. A payment whose
                # amount buys no tier (or carries no amount) books
                # its ledger row below with no subscriber and no
                # promotion — never an invented 'Standard'/'active'.
                _stub_tier = _tier_for_amount(amount)
                if _stub_tier:
                    try:
                        execute_sql("INSERT OR IGNORE INTO subscribers (email, plan, status, join_date) VALUES (?, ?, 'active', datetime('now'))", (email, _stub_tier), commit=True)
                        sub = fetch_one("SELECT * FROM subscribers WHERE email = ?", (email,))
                        sub_id = sub["id"] if isinstance(sub, dict) else (sub[0] if sub else None)
                    except Exception:
                        sub_id = None
            if not email and not sub:
                _dl_mark('noted', 'paid_no_email')
                logger.info(f"[BILLING] Square webhook {event_type} no email — logged only")
                return jsonify({"ok": True, "noted": True, "event": event_type}), 200
            tx = payment_id or event_id or f"square-{sub_email}"
            _booked = _write_ledger(sub_id, sub_email, amount, "paid", tx)
            if _booked:
                # MK-1 (Fix Wave 2): open the held-recognition window
                # for this charge — bookkeeping only, no money moves.
                try:
                    import money_recognition as _mk
                    from db import get_connection as _mk_conn_fn3
                    _mc = _mk_conn_fn3()
                    try:
                        _mk.record_charge(
                            _mc, transaction_id=tx, amount=amount,
                            email=sub_email, subscriber_id=sub_id)
                    finally:
                        _mc.close()
                except Exception as _mk_e2:
                    logger.debug(f"[BILLING] recognition record failed: {_mk_e2}")
            if sub_id:
                _link_square_ids(sub_id, square_customer_id, square_subscription_id)
                _promote(sub_id, amount)
                # Numbering + CRM synchrony (2026-12-10, James's order):
                # the payment FACT turns the customer's 30-day cycle —
                # open cycle closes 'renewed' under this tx, the next
                # opens, the fact lands on the retention timeline, and
                # the ledger row is stamped with the cycle it paid for.
                # Best-effort: the ledger fact above is already written;
                # a CRM failure never breaks the webhook.
                try:
                    import customer_crm as _crm
                    from db import get_connection as _get_conn
                    _conn = _get_conn()
                    try:
                        _crm.record_recharge(_conn, sub_id, amount, tx)
                    finally:
                        _conn.close()
                except Exception as _crm_e:
                    logger.warning(f"[BILLING] CRM cycle turn failed for sub={sub_id}: {_crm_e}")
            # Dunning resolution (Desk A): a landed payment closes
            # any open recovery case for this subscriber.
            try:
                import dunning as _dunning2
                from db import get_connection as _d_conn_fn2
                _dc2 = _d_conn_fn2()
                try:
                    _dunning2.resolve_for_subscriber(
                        _dc2, subscriber_id=sub_id, email=sub_email)
                finally:
                    _dc2.close()
            except Exception:
                pass
            _dl_mark('routed', 'paid')
            logger.info(f"[BILLING] Square paid {sub_email} ${amount if amount is not None else 0:.2f} tx={str(tx)[:12]}")
            return jsonify({"ok": True, "routed": "paid", "email": sub_email, "amount": amount, "tx": tx}), 200

        # Anything else: noted, never written as paid.
        _dl_mark('noted', event_type)
        logger.info(f"[BILLING] Square webhook {event_type} — noted, no ledger write")
        return jsonify({"ok": True, "noted": True, "event": event_type}), 200
    except Exception as e:
        try:
            _dl_mark('error', str(e)[:200])
        except Exception:
            pass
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
    # Fix Wave 2 (L-2): the public answer is a bare ok — merchant id
    # and configuration state are internals and ride behind the admin
    # key only, like every other detail surface.
    configured = (os.environ.get("ADMIN_API_KEY") or "").strip()
    header_key = (request.headers.get("X-Admin-Key") or "").strip()
    auth_header = request.headers.get("Authorization") or ""
    bearer_key = (auth_header.split(" ", 1)[1].strip()
                  if auth_header.lower().startswith("bearer ") else "")
    if configured and (header_key == configured or bearer_key == configured):
        return jsonify({
            "ok": True,
            "square": {
                "webhook": "/webhook/square",
                "sig_configured": bool(os.environ.get("SQUARE_WEBHOOK_SIG_KEY")),
                "merchant": os.environ.get("SQUARE_MERCHANT_ID", ""),
            },
            "stripe": {"webhook": "/webhook/stripe", "configured": bool(os.environ.get("STRIPE_WEBHOOK_SECRET"))},
        }), 200
    return jsonify({"ok": True}), 200
