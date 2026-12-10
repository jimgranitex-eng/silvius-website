"""
Blueprint: verify — CC-3 scannable verify code resolution
(Fix Wave 3, Leg 10, 2026-12-10).

Public (the code IS the credential — it is printed on the piece):
  GET /verify/<code>        human page: the registry record for
                            SLV-ISSUE-#### (fingerprints, release
                            stamp, recipient count — never PII)
  GET /api/verify/<code>    same record as JSON
Both accept ?asset=SLV-A-###### as a binding check: a supplied asset
that is not the asset the code was minted for fails with 409.
Unknown codes 404; non-codes 400. Resolution is read-only.
"""
import os
import logging
from flask import Blueprint, request, jsonify

logger = logging.getLogger("silvius.verify")

verify_bp = Blueprint("verify", __name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db_path():
    return (os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH')
            or os.path.join(BASE_DIR, 'silvius_data.db'))


def _conn():
    from db import get_connection
    return get_connection(_db_path())


def _resolve(code):
    import verify_code as vc
    conn = _conn()
    try:
        return vc.resolve_verify(conn, code,
                                 asset_id=request.args.get('asset'))
    finally:
        conn.close()


_STATUS_HTTP = {'ok': 200, 'not_found': 404, 'invalid': 400,
                'mismatch': 409}


@verify_bp.route("/verify/<code>", methods=["GET"])
def verify_page(code):
    import verify_code as vc
    status, payload = _resolve(code)
    if status != 'ok':
        return (f"This verify code does not resolve: "
                f"{payload.get('error', status)}"), _STATUS_HTTP[status]
    return vc.render_verify_page(payload), 200


@verify_bp.route("/api/verify/<code>", methods=["GET"])
def api_verify(code):
    status, payload = _resolve(code)
    if status != 'ok':
        return jsonify({"ok": False, **payload}), _STATUS_HTTP[status]
    return jsonify({"ok": True, **payload}), 200
