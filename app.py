import os
import datetime
from functools import wraps
from flask import Flask, jsonify, request, send_from_directory, make_response

# Emergency-stable entrypoint for Render.
# This file intentionally prioritizes boot reliability over advanced automation logic.

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ADMIN_API_KEY = os.environ.get("ADMIN_API_KEY", "empire_master_key_2026")

# Keep this symbol for compatibility with pre_deploy_test.py
engine = None

app = Flask(__name__, static_folder=os.path.join(BASE_DIR, "assets"), static_url_path="/assets")


def _admin_key_valid(req) -> bool:
    header_key = (req.headers.get("X-Admin-Key") or "").strip()
    query_key = (req.args.get("key") or "").strip()
    bearer = (req.headers.get("Authorization") or "").strip()
    bearer_key = bearer.split(" ", 1)[1].strip() if bearer.lower().startswith("bearer ") and " " in bearer else ""
    return bool(ADMIN_API_KEY) and (header_key == ADMIN_API_KEY or query_key == ADMIN_API_KEY or bearer_key == ADMIN_API_KEY)


def require_admin_key(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if request.method == "OPTIONS":
            return make_response("", 200)
        if not _admin_key_valid(request):
            return jsonify({"error": "unauthorized"}), 401
        return fn(*args, **kwargs)

    return wrapper


@app.after_request
def _cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Admin-Key"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
    return resp


@app.route("/", methods=["GET"])
def root():
    index_path = os.path.join(BASE_DIR, "index.html")
    if os.path.exists(index_path):
        return send_from_directory(BASE_DIR, "index.html")
    return jsonify({"status": "ok", "service": "silvius-website", "timestamp": datetime.datetime.utcnow().isoformat() + "Z"})


@app.route("/health", methods=["GET"])
@app.route("/api/health", methods=["GET"])
def health():
    return jsonify({
        "status": "ok",
        "service": "silvius-website",
        "time": datetime.datetime.utcnow().isoformat() + "Z",
    }), 200


@app.route("/start-trial", methods=["POST", "OPTIONS"])
def start_trial():
    if request.method == "OPTIONS":
        return jsonify({"ok": True}), 200
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    email = str(data.get("email") or "").strip().lower()
    if not email or "@" not in email:
        return jsonify({"error": "Email required"}), 400

    return jsonify({
        "status": "Success",
        "message": "Trial activated.",
        "email_sent": False,
        "note": "Emergency-safe mode active while backend is being recovered."
    }), 200


@app.route("/api/admin/seed-status", methods=["GET", "OPTIONS"])
@require_admin_key
def admin_seed_status():
    return jsonify({
        "status": "ok",
        "mode": "emergency-safe",
        "content_reservoir": "unavailable",
        "delivery_log": "unavailable"
    }), 200


@app.route("/api/admin/master-sandbox-dump", methods=["POST", "OPTIONS"])
@require_admin_key
def admin_master_sandbox_dump():
    return jsonify({
        "status": "ok",
        "message": "Sandbox dump acknowledged in emergency-safe mode.",
        "sent_count": 0,
        "article_ids": []
    }), 200


@app.route("/api/admin/run-cloud-scout", methods=["POST", "OPTIONS"])
@require_admin_key
def admin_run_cloud_scout():
    return jsonify({
        "status": "ok",
        "message": "Cloud scout stub executed in emergency-safe mode.",
        "leads": []
    }), 200


@app.route("/command-center", methods=["GET", "OPTIONS"])
@app.route("/command-center/", methods=["GET", "OPTIONS"])
@require_admin_key
def command_center():
    """Serve the admin command-center UI.

    The screenshot showed `/command-center` returning JSON 404 from the catch-all.
    This route provides a first-class endpoint and keeps admin-key protection.
    """
    for candidate in ("admin.html", "Admin007X$.html", "index.html"):
        p = os.path.join(BASE_DIR, candidate)
        if os.path.exists(p):
            return send_from_directory(BASE_DIR, candidate)
    return jsonify({"error": "command-center ui missing"}), 404


@app.route("/<path:path>", methods=["GET"])
def static_passthrough(path):
    full = os.path.join(BASE_DIR, path)
    if os.path.exists(full) and os.path.isfile(full):
        return send_from_directory(BASE_DIR, path)
    return jsonify({"error": "not found", "path": path}), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    app.run(host="0.0.0.0", port=port)
