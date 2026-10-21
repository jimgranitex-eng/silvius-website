"""
Blueprint: support — Mini-Bot customer support (90% auto-handle).

Extracted from app.py to break the God File.
- Tier 1: canned + 9Router LLM
- Tier 2/3: escalation, admin queue

This is the reference extraction: other blueprints (billing, admin, content...)
will follow this pattern.

Source inspiration: irfanbob26/AI-Chatbot intents.json + ConvoStack widget.
"""
import os
import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger("silvius.support")

support_bp = Blueprint("support", __name__)

# Lazy import so blueprint can be imported without circular app dependency
def _get_support_deps():
    try:
        from support_bot import answer as support_answer, ensure_support_schema, SUPPORT_FAQS
        from db import fetch_all as _fetch_all, fetch_one as _fetch_one, scalar as _scalar, execute_sql as _exec
        ensure_support_schema()
        return support_answer, ensure_support_schema, SUPPORT_FAQS, _fetch_all, _fetch_one, _scalar, _exec
    except Exception as e:
        logger.warning("support deps failed: %s", e)
        return None, None, [], None, None, None, None

# Rate-limit helper imported from app's _check_rate_limit — try both
def _rate_ok(key: str) -> bool:
    try:
        from app import _check_rate_limit  # type: ignore
        return _check_rate_limit(key)
    except Exception:
        return True  # fail-open if helper not yet loaded


@support_bp.route("/api/support/chat", methods=["POST", "OPTIONS"])
def api_support_chat():
    if request.method == "OPTIONS":
        return "", 204
    try:
        data = request.get_json(silent=True) or {}
        message = (data.get("message") or data.get("prompt") or request.form.get("message") or "").strip()
        email = (data.get("email") or "").strip() or None
        session_id = (data.get("session_id") or request.headers.get("X-Session-Id") or "").strip() or None
        history_len = int(data.get("history_len") or 0)
        if not message:
            return jsonify({"ok": False, "error": "message required"}), 400
        if not _rate_ok(request.remote_addr or "anon"):
            return jsonify({"ok": False, "error": "rate limited, try in 60s"}), 429
        support_answer, _, _, _, _, _, _ = _get_support_deps()
        if support_answer is None:
            return jsonify({"ok": False, "error": "support bot unavailable"}), 500
        result = support_answer(message, email=email, session_id=session_id or request.remote_addr, history_len=history_len)
        return jsonify({"ok": True, **result}), 200
    except Exception as e:
        logger.exception("support chat failed: %s", e)
        return jsonify({"ok": False, "error": "chat failed"}), 500


@support_bp.route("/api/support/faq", methods=["GET"])
def api_support_faq():
    try:
        _, ensure_support_schema, _, _fetch_all, _, _, _ = _get_support_deps()
        ensure_support_schema()
        faqs = _fetch_all("SELECT tag, category, question, answer, hits FROM support_faqs ORDER BY hits DESC")
        return jsonify({"ok": True, "faqs": faqs, "count": len(faqs)}), 200
    except Exception as e:
        logger.exception("support faq failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@support_bp.route("/api/support/faq/search", methods=["POST"])
def api_support_faq_search():
    try:
        _, _, _, _fetch_all, _, _, _ = _get_support_deps()
        q = (request.get_json(silent=True) or {}).get("q", "").strip().lower()
        if not q:
            return jsonify({"ok": False, "error": "q required"}), 400
        faqs = _fetch_all("SELECT tag, category, question, answer FROM support_faqs")
        scored = []
        for f in faqs:
            text = f"{f['tag']} {f['category']} {f['question']}".lower()
            score = sum(1 for w in q.split() if w in text)
            if score:
                scored.append((score, f))
        scored.sort(key=lambda x: x[0], reverse=True)
        return jsonify({"ok": True, "results": [f for s, f in scored[:5]]}), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@support_bp.route("/api/support/ticket", methods=["POST"])
def api_support_ticket_create():
    try:
        from support_bot import create_ticket, add_message, sentiment
        data = request.get_json(silent=True) or {}
        email = (data.get("email") or "").strip()
        subject = (data.get("subject") or data.get("message") or "").strip()
        if not subject:
            return jsonify({"ok": False, "error": "subject/message required"}), 400
        tid = create_ticket(email or None, subject, "general", None, sentiment(subject), False, "", None, False)
        add_message(tid, "user", subject, via="user")
        return jsonify({"ok": True, "ticket_id": tid}), 200
    except Exception as e:
        logger.exception("support ticket create failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@support_bp.route("/api/support/health", methods=["GET"])
def api_support_health():
    try:
        _, ensure_support_schema, SUPPORT_FAQS, _, _, _scalar, _ = _get_support_deps()
        ensure_support_schema()
        total = _scalar("SELECT COUNT(*) FROM support_tickets") or 0
        auto = _scalar("SELECT COUNT(*) FROM support_tickets WHERE auto_resolved=1") or 0
        rate = round(auto / total * 100, 1) if total else 0
        return jsonify({"ok": True, "intents": len(SUPPORT_FAQS) if SUPPORT_FAQS else 14, "tickets": total, "auto_rate": rate, "nine_router": bool(os.getenv("NINE_ROUTER_URL"))}), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# Admin sub-routes under same blueprint (require_admin_key)
def _admin_ok(req):
    try:
        from app import _admin_key_valid  # type: ignore
        return _admin_key_valid(req)
    except Exception:
        return False


@support_bp.route("/api/admin/support/tickets", methods=["GET"])
def api_admin_support_tickets():
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        _, ensure_support_schema, _, _fetch_all, _fetch_one, _, _ = _get_support_deps()
        ensure_support_schema()
        status = request.args.get("status")
        q = "SELECT * FROM support_tickets ORDER BY created_at DESC LIMIT 200"
        params = ()
        if status:
            q = "SELECT * FROM support_tickets WHERE status=? ORDER BY created_at DESC LIMIT 200"
            params = (status,)
        rows = _fetch_all(q, params)
        total = _fetch_one("SELECT COUNT(*) as c FROM support_tickets")
        auto = _fetch_one("SELECT COUNT(*) as c FROM support_tickets WHERE auto_resolved=1")
        escal = _fetch_one("SELECT COUNT(*) as c FROM support_tickets WHERE escalated=1")
        return jsonify({"ok": True, "tickets": rows, "stats": {"total": total["c"] if total else 0, "auto_resolved": auto["c"] if auto else 0, "escalated": escal["c"] if escal else 0, "auto_rate": round((auto["c"] / total["c"] * 100) if total and total["c"] else 0, 1)}}), 200
    except Exception as e:
        logger.exception("admin support tickets failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@support_bp.route("/api/admin/support/ticket/<int:ticket_id>", methods=["GET"])
def api_admin_support_ticket_detail(ticket_id):
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        _, _, _, _fetch_all, _fetch_one, _, _ = _get_support_deps()
        t = _fetch_one("SELECT * FROM support_tickets WHERE id=?", (ticket_id,))
        if not t:
            return jsonify({"ok": False, "error": "not found"}), 404
        msgs = _fetch_all("SELECT * FROM support_messages WHERE ticket_id=? ORDER BY created_at ASC", (ticket_id,))
        return jsonify({"ok": True, "ticket": t, "messages": msgs}), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@support_bp.route("/api/admin/support/ticket/<int:ticket_id>/reply", methods=["POST"])
def api_admin_support_ticket_reply(ticket_id):
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        data = request.get_json(silent=True) or {}
        content = (data.get("content") or data.get("message") or "").strip()
        if not content:
            return jsonify({"ok": False, "error": "content required"}), 400
        from support_bot import add_message
        from db import execute_sql as _ex
        add_message(ticket_id, "assistant", content, via="human")
        _ex("UPDATE support_tickets SET status='responded', assigned_to='human' WHERE id=?", (ticket_id,), commit=True)
        return jsonify({"ok": True}), 200
    except Exception as e:
        logger.exception("admin reply failed: %s", e)
        return jsonify({"ok": False, "error": str(e)}), 500


@support_bp.route("/api/admin/support/ticket/<int:ticket_id>/resolve", methods=["POST"])
def api_admin_support_ticket_resolve(ticket_id):
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    try:
        from db import execute_sql as _ex
        _ex("UPDATE support_tickets SET status='resolved', resolved_at=CURRENT_TIMESTAMP WHERE id=?", (ticket_id,), commit=True)
        return jsonify({"ok": True}), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
