"""
Blueprint: reviews — the customer reviews / success-story / gratitude
wall + the referral intake (James's order 2026-12-10 01:39 ET).

Follows the support blueprint's extraction pattern: lazy deps, the
house rate limiter, and the house admin key for the moderation side.

Public:
  GET  /reviews                 the wall page (reviews.html)
  GET  /api/reviews             APPROVED submissions only, display-safe
                                (SLV-C number + issue/transaction ride
                                the piece; email never leaves the queue)
  POST /api/reviews             submit -> moderation queue (pending)
  POST /api/referrals           record a referral (names + emails only)

House (X-Admin-Key):
  GET  /api/admin/reviews       the moderation queue
  POST /api/admin/reviews/<id>/moderate   {action: approve|reject}
  GET  /api/admin/referrals     the referral book (follow-up reads it)
"""
import os
import logging
from flask import Blueprint, request, jsonify, send_from_directory

logger = logging.getLogger("silvius.reviews")

reviews_bp = Blueprint("reviews", __name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db_path():
    # Resolved per call (same env order as db.py) so the path follows
    # the running config — and tests can point it at a scratch book.
    return (os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH')
            or os.path.join(BASE_DIR, 'silvius_data.db'))


def _conn():
    from db import get_connection
    return get_connection(_db_path())


def _rate_ok(key: str) -> bool:
    try:
        from app import _check_rate_limit  # type: ignore
        return _check_rate_limit(key)
    except Exception:
        return True  # fail-open if helper not yet loaded (support-bp pattern)


def _admin_ok(req) -> bool:
    try:
        from app import _admin_key_valid  # type: ignore
        return _admin_key_valid(req)
    except Exception:
        # Standalone (lab/test) fallback — identical semantics to
        # app._admin_key_valid: X-Admin-Key or Bearer vs ADMIN_API_KEY.
        configured = (os.environ.get('ADMIN_API_KEY') or '').strip()
        if not configured:
            return False
        header_key = (req.headers.get('X-Admin-Key') or '').strip()
        auth_header = req.headers.get('Authorization') or ''
        bearer_key = (auth_header.split(' ', 1)[1].strip()
                      if auth_header.lower().startswith('bearer ') else '')
        return header_key == configured or bearer_key == configured


@reviews_bp.route("/reviews", methods=["GET"])
def reviews_page():
    return send_from_directory(BASE_DIR, 'reviews.html')


@reviews_bp.route("/api/reviews", methods=["GET"])
def api_reviews_public():
    try:
        import reviews as reviews_mod
        conn = _conn()
        try:
            rows = reviews_mod.list_public_reviews(conn)
        finally:
            conn.close()
        return jsonify({"ok": True, "reviews": rows, "count": len(rows)}), 200
    except Exception as e:
        logger.exception("public reviews read failed: %s", e)
        return jsonify({"ok": False, "error": "reviews unavailable"}), 500


@reviews_bp.route("/api/reviews", methods=["POST"])
def api_reviews_submit():
    try:
        if not _rate_ok(request.remote_addr or "anon"):
            return jsonify({"ok": False, "error": "rate limited, try in 60s"}), 429
        data = request.get_json(silent=True) or {}
        import reviews as reviews_mod
        conn = _conn()
        try:
            out = reviews_mod.submit_review(
                conn,
                email=data.get("email"),
                display_name=data.get("display_name") or data.get("name"),
                kind=(data.get("kind") or "review").strip(),
                rating=data.get("rating"),
                title=data.get("title"),
                body=data.get("body") or data.get("text"),
                issue_ref=data.get("issue_ref"),
                transaction_ref=data.get("transaction_ref"),
            )
        finally:
            conn.close()
        return jsonify({"ok": True, **out,
                        "note": "queued for moderation — thank you"}), 200
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("review submit failed: %s", e)
        return jsonify({"ok": False, "error": "submit failed"}), 500


@reviews_bp.route("/api/referrals", methods=["POST"])
def api_referrals_submit():
    try:
        if not _rate_ok(request.remote_addr or "anon"):
            return jsonify({"ok": False, "error": "rate limited, try in 60s"}), 429
        data = request.get_json(silent=True) or {}
        import reviews as reviews_mod
        conn = _conn()
        try:
            out = reviews_mod.submit_referral(
                conn,
                referrer_email=data.get("referrer_email") or data.get("your_email"),
                referrer_name=data.get("referrer_name") or data.get("your_name"),
                referred_email=data.get("referred_email") or data.get("friend_email"),
                referred_name=data.get("referred_name") or data.get("friend_name"),
                note=data.get("note"),
            )
        finally:
            conn.close()
        return jsonify({"ok": True, **out,
                        "note": "recorded — thank you for passing it on"}), 200
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("referral submit failed: %s", e)
        return jsonify({"ok": False, "error": "submit failed"}), 500


@reviews_bp.route("/api/admin/reviews", methods=["GET"])
def api_admin_reviews_queue():
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        import reviews as reviews_mod
        conn = _conn()
        try:
            rows = reviews_mod.list_pending_reviews(conn)
        finally:
            conn.close()
        return jsonify({"ok": True, "pending": rows, "count": len(rows)}), 200
    except Exception as e:
        logger.exception("admin reviews queue failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@reviews_bp.route("/api/admin/reviews/<int:review_id>/moderate", methods=["POST"])
def api_admin_reviews_moderate(review_id):
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        data = request.get_json(silent=True) or {}
        action = (data.get("action") or "").strip()
        import reviews as reviews_mod
        conn = _conn()
        try:
            status = reviews_mod.moderate_review(
                conn, review_id, action,
                moderated_by=data.get("moderated_by") or "house")
        finally:
            conn.close()
        return jsonify({"ok": True, "id": review_id, "status": status}), 200
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("moderate failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@reviews_bp.route("/api/admin/referrals", methods=["GET"])
def api_admin_referrals():
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        import reviews as reviews_mod
        conn = _conn()
        try:
            rows = reviews_mod.list_referrals(conn)
        finally:
            conn.close()
        return jsonify({"ok": True, "referrals": rows, "count": len(rows)}), 200
    except Exception as e:
        logger.exception("admin referrals failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500
