import os
import threading
import time
import json
from datetime import datetime
from flask import Flask, request, send_from_directory, jsonify, abort
from flask_cors import CORS
import sqlite3

app = Flask(__name__, static_folder='')
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)

CURRENT_ENGINE_VERSION = "XNS_v1.0.3e | Render Sync Patch"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _enqueue_trial_activation(payload):
    em = payload.get('email', '')
    tp = payload.get('topic', 'general')
    src = payload.get('source', 'legacy')
    rf = payload.get('referrer', '')

    # Persist to SQLite local fallback database (robust against Render FS IO issues)
    db_path = os.path.join(BASE_DIR, 'empire_customers.db')
    try:
        conn = sqlite3.connect(db_path, timeout=5)
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO delivery_logs (email, topic, source, referrer, timestamp) VALUES (?,?,?,?,?)",
            (em, tp, src, rf, int(time.time()))
        )
        conn.commit()
        conn.close()
    except Exception as e:
        # Make DB failures visible in logs so they are not silent
        print(f"DB Error: {e}")

    resend_key = os.environ.get('RESEND_API_KEY')
    if resend_key and resend_key.lower() != 'change-me' and 'resend' in globals():
        try:
            resend.Emails.send({
                "from": os.environ.get('SENDER_EMAIL', 'onboarding@resend.dev'),
                "to": em,
                "subject": "Your Silvius Trial",
                "html": "<p>Welcome to Silvius.</p>"
            })
        except Exception:
            # swallow provider errors in local fallback
            pass


@app.route('/')
def serve_index():
    try:
        return send_from_directory(BASE_DIR, 'index.html')
    except Exception:
        return "Index Page Not Found", 404


@app.route('/admin')
def serve_admin():
    try:
        return send_from_directory(os.path.join(BASE_DIR, 'templates'), 'admin.html')
    except Exception:
        return "Admin Page Not Found", 404


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def legacy_start_trial():
    if request.method == 'OPTIONS':
        return '', 204
    data = request.get_json(silent=True)
    if not data:
        data = {k: v for k, v in request.form.items()}
    email = (data.get('email') or data.get('email_address') or '').strip() if data else ''
    if not email or '@' not in email:
        return jsonify({"success": False, "error": "Invalid email address"}), 400
    payload = {'email': email, 'topic': data.get('topic', 'general'), 'source': data.get('source', 'legacy'), 'referrer': data.get('referrer', '')}
    # enqueue background work (best-effort inline helper)
    try:
        t = threading.Thread(target=_enqueue_trial_activation, args=(payload,))
        t.daemon = True
        t.start()
    except Exception:
        # fallback to synchronous write if threading fails
        _enqueue_trial_activation(payload)

    return jsonify({"success": True, "message": "Trial activated successfully", "email": email, "topic": payload['topic']}), 200


@app.route('/api/stats')
def mock_api_stats():
    return jsonify({"status": "active", "total_subscribers": 1240, "active_trials": 85, "conversion_rate": "12.4%"})


@app.route('/api/storefront-preview')
def mock_storefront():
    return jsonify({"status": "preview_ready", "headline": "Your unfair edge starts here.", "preview_text": "Live positioning will appear here.", "cta_text": "Start My 3-Day Trial"})


@app.route('/api/office/theme')
def mock_theme():
    return jsonify({"theme": "dark"})


@app.route('/api/marketing/stream')
@app.route('/api/service/stream')
def mock_streams():
    def generate():
        yield "data: {\"type\": \"system\", \"message\": \"Stream connected\"}\n\n"
    return app.response_class(generate(), mimetype='text/event-stream')


@app.route('/api/admin/delivery-status')
def live_delivery_status():
    db_path = os.path.join(BASE_DIR, 'empire_customers.db')
    recent_logs = []
    total = 0
    try:
        if os.path.exists(db_path):
            conn = sqlite3.connect(db_path)
            cur = conn.cursor()
            cur.execute("SELECT email FROM delivery_logs ORDER BY timestamp DESC LIMIT 10")
            rows = cur.fetchall()
            recent_logs = [f"Local signup: {r[0]}" for r in rows]
            cur.execute("SELECT COUNT(1) FROM delivery_logs")
            total = cur.fetchone()[0] or 0
            conn.close()
    except Exception as e:
        recent_logs.append(f"Error reading local logs: {e}")
    return jsonify({
        "status": "online",
        "mode": "local_fallback",
        "deliveries_today": total,
        "pending_queue": 0,
        "recent_logs": recent_logs if recent_logs else ["No local trials logged yet."]
    })


@app.route('/api/admin/manager-status')
def mock_manager_status():
    return jsonify({"system_status": "nominal", "active_agents": 3, "cpu_load": "14%"})


@app.route('/api/health')
def health_check():
    return jsonify({"status": "healthy", "email_mode": "local"})


if __name__ == '__main__':
    app.run(debug=True, port=5000)
