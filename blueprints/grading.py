"""
Blueprint: grading — the per-issue customer grade of the letter
itself (James's order 2026-12-10 01:52 ET; a feature from his
original code, lost in the v3 rewrite).

Follows the reviews blueprint's extraction pattern: lazy deps, the
house rate limiter, the house admin key for the house side.

Public (token-signed — the token IS the credential, minted at the
send choke point and tied to the delivery record):
  GET  /grade            the grading page. A one-tap star/like in
                         the email lands here with ?stars= / ?liked=
                         and records on landing; the page then takes
                         the comment + tags (same grade row, updated).
  POST /api/grade        JSON {token, stars, liked, comment, tags}
  POST /api/grade-form   the page's own form post (same effect)
  GET  /api/grade/state  ?token= -> the current grade (page prefill)
  POST /api/rate-issue   LEGACY compatibility: the pre-v3 surface
                         {email, article_id, rating}. Writes into
                         the new system of record (issue_grading)
                         and mirrors the star into the legacy
                         issue_ratings row it superseded.

House (X-Admin-Key):
  GET  /api/admin/grades                 recent grades
  GET  /api/admin/preferences/<id>       one customer's profile
"""
import os
import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger("silvius.grading")

grading_bp = Blueprint("grading", __name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db_path():
    return (os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH')
            or os.path.join(BASE_DIR, 'silvius_data.db'))


def _conn():
    from db import get_connection
    return get_connection(_db_path())


def _secret():
    try:
        from app import TOKEN_SECRET  # type: ignore
        return TOKEN_SECRET
    except Exception:
        return (os.environ.get('GRADE_TOKEN_SECRET')
                or os.environ.get('TOKEN_SECRET')
                or 'silvius-grade-lab-secret')


def _base_url():
    return (os.environ.get('BASE_URL') or 'https://silvius.world').rstrip('/')


def _rate_ok(key: str) -> bool:
    try:
        from app import _check_rate_limit  # type: ignore
        return _check_rate_limit(key)
    except Exception:
        return True


def _admin_ok(req) -> bool:
    try:
        from app import _admin_key_valid  # type: ignore
        return _admin_key_valid(req)
    except Exception:
        configured = (os.environ.get('ADMIN_API_KEY') or '').strip()
        if not configured:
            return False
        header_key = (req.headers.get('X-Admin-Key') or '').strip()
        auth_header = req.headers.get('Authorization') or ''
        bearer_key = (auth_header.split(' ', 1)[1].strip()
                      if auth_header.lower().startswith('bearer ') else '')
        return header_key == configured or bearer_key == configured


def _record_from_payload(conn, payload, source, stars=None, liked=None,
                         comment=None, tags=None):
    import issue_grading as ig
    return ig.record_grade(
        conn,
        subscriber_id=payload.get('sid'),
        email=payload.get('em'),
        asset_id=payload.get('as'),
        article_id=payload.get('ar'),
        stars=stars, liked=liked, comment=comment, tags=tags,
        source=source, require_delivery=True)


@grading_bp.route("/grade", methods=["GET"])
def grade_page():
    import issue_grading as ig
    token = request.args.get('t') or ''
    payload = ig.verify_grade_token(_secret(), token)
    if not payload:
        return ("This grading link is not valid. Please use the link "
                "in your newsletter."), 401
    notice = None
    conn = _conn()
    try:
        # One-tap capture: a star/like link records on landing.
        stars = request.args.get('stars')
        liked = request.args.get('liked')
        if stars is not None or liked is not None:
            try:
                _record_from_payload(
                    conn, payload, 'email_link',
                    stars=int(stars) if stars is not None else None,
                    liked=(int(liked) if liked is not None else None))
                notice = 'Recorded — thank you. Anything to add below?'
            except (ValueError, TypeError) as e:
                notice = f'Not recorded: {e}'
        current = ig.get_grade(
            conn, subscriber_id=payload.get('sid'),
            email=payload.get('em'), asset_id=payload.get('as'),
            article_id=payload.get('ar'))
    finally:
        conn.close()
    return ig.render_grade_page(_base_url(), token, payload,
                                current=current, notice=notice), 200


@grading_bp.route("/api/grade", methods=["POST"])
def api_grade():
    import issue_grading as ig
    try:
        if not _rate_ok(request.remote_addr or "anon"):
            return jsonify({"ok": False,
                            "error": "rate limited, try in 60s"}), 429
        data = request.get_json(silent=True) or {}
        payload = ig.verify_grade_token(_secret(), data.get('token') or '')
        if not payload:
            return jsonify({"ok": False, "error": "invalid token"}), 401
        conn = _conn()
        try:
            out = _record_from_payload(
                conn, payload, data.get('source') or 'email_link',
                stars=data.get('stars'), liked=data.get('liked'),
                comment=data.get('comment'), tags=data.get('tags'))
        finally:
            conn.close()
        return jsonify({"ok": True, **out}), 200
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("grade submit failed: %s", e)
        return jsonify({"ok": False, "error": "grade failed"}), 500


@grading_bp.route("/api/grade-form", methods=["POST"])
def api_grade_form():
    import issue_grading as ig
    token = request.form.get('t') or ''
    payload = ig.verify_grade_token(_secret(), token)
    if not payload:
        return "This grading link is not valid.", 401
    conn = _conn()
    try:
        _record_from_payload(
            conn, payload, 'email_link',
            comment=request.form.get('comment') or None,
            tags=request.form.getlist('tags'))
        current = ig.get_grade(
            conn, subscriber_id=payload.get('sid'),
            email=payload.get('em'), asset_id=payload.get('as'),
            article_id=payload.get('ar'))
    except ValueError as e:
        return f"Not recorded: {e}", 400
    finally:
        conn.close()
    return ig.render_grade_page(
        _base_url(), token, payload, current=current,
        notice='Saved — thank you. Your next issues will show it.'), 200


@grading_bp.route("/api/grade/state", methods=["GET"])
def api_grade_state():
    import issue_grading as ig
    payload = ig.verify_grade_token(_secret(),
                                    request.args.get('token') or '')
    if not payload:
        return jsonify({"ok": False, "error": "invalid token"}), 401
    conn = _conn()
    try:
        current = ig.get_grade(
            conn, subscriber_id=payload.get('sid'),
            email=payload.get('em'), asset_id=payload.get('as'),
            article_id=payload.get('ar'))
    finally:
        conn.close()
    return jsonify({"ok": True, "grade": current}), 200


@grading_bp.route("/api/rate-issue", methods=["POST"])
def api_rate_issue_legacy():
    """The pre-v3 surface, kept working ON TOP of the new system:
    {email, article_id, rating} records a stars-only grade in
    issue_grades (source 'legacy_api', no delivery proof — the old
    surface never had one) and mirrors the star into the legacy
    issue_ratings row, whose (email, article) upsert semantics the
    old tests still assert. Returns {ok, count} with count = the
    member's legacy rating rows."""
    import issue_grading as ig
    try:
        if not _rate_ok(request.remote_addr or "anon"):
            return jsonify({"ok": False,
                            "error": "rate limited, try in 60s"}), 429
        data = request.get_json(silent=True) or {}
        email = (data.get('email') or '').strip()
        article_id = data.get('article_id')
        rating = data.get('rating')
        if not email or article_id is None or rating is None:
            return jsonify({"ok": False,
                            "error": "email, article_id, rating required"}), 400
        conn = _conn()
        try:
            ig.record_grade(conn, email=email, article_id=int(article_id),
                            stars=int(rating), source='legacy_api',
                            require_delivery=False)
            # Mirror into the superseded table (its own upsert). The
            # table is canonical (db.py), but a thin book may not have
            # run init_schema — create it rather than 500.
            conn.execute(
                "CREATE TABLE IF NOT EXISTS issue_ratings ("
                " id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT,"
                " article_id INTEGER, rating INTEGER,"
                " created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
            conn.commit()
            existing = conn.execute(
                "SELECT id FROM issue_ratings WHERE email = ?"
                " AND article_id = ?", (email, int(article_id))).fetchone()
            if existing:
                conn.execute(
                    "UPDATE issue_ratings SET rating = ? WHERE id = ?",
                    (int(rating), existing[0]))
            else:
                conn.execute(
                    "INSERT INTO issue_ratings (email, article_id, rating)"
                    " VALUES (?, ?, ?)", (email, int(article_id), int(rating)))
            conn.commit()
            count = conn.execute(
                "SELECT COUNT(*) FROM issue_ratings WHERE email = ?",
                (email,)).fetchone()[0]
        finally:
            conn.close()
        return jsonify({"ok": True, "count": count}), 200
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    except Exception as e:
        logger.exception("legacy rate-issue failed: %s", e)
        return jsonify({"ok": False, "error": "rate failed"}), 500


@grading_bp.route("/api/admin/grades", methods=["GET"])
def api_admin_grades():
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    import issue_grading as ig
    conn = _conn()
    try:
        rows = ig.list_recent_grades(conn)
    finally:
        conn.close()
    return jsonify({"ok": True, "grades": rows, "count": len(rows)}), 200


@grading_bp.route("/api/admin/preferences/<int:subscriber_id>",
                  methods=["GET"])
def api_admin_preferences(subscriber_id):
    if not _admin_ok(request):
        return jsonify({"ok": False, "error": "unauthorized"}), 401
    import issue_grading as ig
    conn = _conn()
    try:
        profile = ig.stored_profile(conn, subscriber_id)
        adjustments = ig.serve_adjustments(conn, subscriber_id)
    finally:
        conn.close()
    return jsonify({"ok": True, "profile": profile,
                    "serve_adjustments": adjustments}), 200
