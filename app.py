import os
import threading
import time
import json
from datetime import datetime
from flask import Flask, request, send_from_directory, jsonify, abort
from flask_cors import CORS

app = Flask(__name__, static_folder='')
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)

CURRENT_ENGINE_VERSION = "XNS_v1.0.3d | Local Mode Active"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

def _enqueue_trial_activation(payload):
    em = payload.get('email', '')
    tp = payload.get('topic', 'general')
    src = payload.get('source', 'legacy')
    rf = payload.get('referrer', '')
    
    log_path = os.path.join(BASE_DIR, 'instant_deliveries.log')
    with open(log_path, 'a') as f:
        f.write(f"{em}\t{tp}\t{src}\t{rf}\t{int(time.time())}\n")
        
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
<<<<<<< HEAD
<<<<<<< HEAD
        return send_from_directory(os.path.join(BASE_DIR, 'templates'), 'admin.html')
=======
<<<<<<< HEAD
        return send_from_directory(BASE_DIR, 'admin.html')
=======
        return send_from_directory(app.root_path, 'admin.html')
>>>>>>> 2f8e6c3 (Master Patch v1.0.3d: Explicit Local Mode fallback and restored Admin telemetry routes)
>>>>>>> b557935c4eb18e0a41656925dd5811920d58d204
=======
        return send_from_directory(os.path.join(BASE_DIR, 'templates'), 'admin.html')
>>>>>>> 55d6783 (HOTFIX: Total file reconstruction to remove nested Git markers (v1.0.3d-CLEAN))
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
    payload = {'email': email, 'topic': data.get('topic', 'general'), 'source': data.get('source', 'legacy')}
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
<<<<<<< HEAD
    # Read local instant_deliveries.log and present recent local trial signups
=======
>>>>>>> 55d6783 (HOTFIX: Total file reconstruction to remove nested Git markers (v1.0.3d-CLEAN))
    log_path = os.path.join(BASE_DIR, 'instant_deliveries.log')
    recent_logs = []
    lines = []
    try:
        if os.path.exists(log_path):
<<<<<<< HEAD
            with open(log_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                # Get the last 10 entries, reverse them for newest first
=======
            with open(log_path, 'r') as f:
                lines = f.readlines()
>>>>>>> 55d6783 (HOTFIX: Total file reconstruction to remove nested Git markers (v1.0.3d-CLEAN))
                for line in reversed(lines[-10:]):
                    parts = line.strip().split('\t')
                    if len(parts) >= 1:
                        recent_logs.append(f"Local signup: {parts[0]}")
    except Exception:
        recent_logs.append("Error reading local logs.")
<<<<<<< HEAD

    return jsonify({
        "status": "online",
        "mode": "local_fallback",
        "deliveries_today": len(lines) if os.path.exists(log_path) else 0,
        "pending_queue": 0,
        "recent_logs": recent_logs if recent_logs else ["No local trials logged yet."]
    })

=======
    return jsonify({"status": "online", "mode": "local_fallback", "deliveries_today": len(lines) if os.path.exists(log_path) else 0, "pending_queue": 0, "recent_logs": recent_logs if recent_logs else ["No local trials logged yet."]})
>>>>>>> 55d6783 (HOTFIX: Total file reconstruction to remove nested Git markers (v1.0.3d-CLEAN))

@app.route('/api/admin/manager-status')
def mock_manager_status():
    return jsonify({"system_status": "nominal", "active_agents": 3, "cpu_load": "14%"})

@app.route('/api/health')
def health_check():
    return jsonify({"status": "healthy", "email_mode": "local"})

if __name__ == '__main__':
    app.run(debug=True, port=5000)
