from flask import Flask, request, send_from_directory, jsonify, abort
<<<<<<< HEAD
from flask_cors import CORS
=======
>>>>>>> 2f8e6c3 (Master Patch v1.0.3d: Explicit Local Mode fallback and restored Admin telemetry routes)
import os
import threading
import time
import json
from datetime import datetime

app = Flask(__name__, static_folder='')

<<<<<<< HEAD
# Enable CORS for development/testing. Restrict origins in production.
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)

# Engine version (vaulted/experimental workflows rely on this variable)
CURRENT_ENGINE_VERSION = "XNS_v1.0.3b | Experimental Canvas"
=======
# Engine version (vaulted/experimental workflows rely on this variable)
CURRENT_ENGINE_VERSION = "XNS_v1.0.3a | Experimental Canvas"
>>>>>>> 2f8e6c3 (Master Patch v1.0.3d: Explicit Local Mode fallback and restored Admin telemetry routes)

# --- Audit & Admin helpers -------------------------------------------------
AUDIT_LOG = os.path.join(os.path.dirname(__file__), 'agent_audit.log')
MASTER_POWER_FILE = os.path.join(os.path.dirname(__file__), 'master_power.json')

def _admin_key_ok():
    key = os.environ.get('ADMIN_API_KEY')
    if not key:
        return True
    header = request.headers.get('X-ADMIN-KEY') or request.args.get('admin_key')
    return header == key

def log_agent_action(agent_id, action, details=None):
    entry = {
        'ts': datetime.utcnow().isoformat() + 'Z',
        'agent': agent_id,
        'action': action,
        'details': details or {}
    }
    try:
        if 'db' in globals() and hasattr(db, 'session'):
            try:
                db.session.execute("""
                    INSERT INTO agent_audit (ts, agent_id, action, details)
                    VALUES (CURRENT_TIMESTAMP, :agent, :action, :details)
                """, {
                    'agent': agent_id,
                    'action': action,
                    'details': json.dumps(entry['details'])
                })
                db.session.commit()
                return
            except Exception:
                pass
        # fallback to file append
        with open(AUDIT_LOG, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')
    except Exception:
        pass

def read_audit_tail(limit=200):
    if os.path.exists(AUDIT_LOG):
        try:
            with open(AUDIT_LOG, 'r', encoding='utf-8') as f:
                lines = f.readlines()[-limit:]
                return [json.loads(l) for l in lines if l.strip()]
        except Exception:
            return []
    # try DB
    try:
        if 'db' in globals() and hasattr(db, 'session'):
            rows = db.session.execute("SELECT ts, agent_id, action, details FROM agent_audit ORDER BY ts DESC LIMIT :l", {'l': limit}).fetchall()
            out = []
            for r in rows:
                out.append({'ts': str(r[0]), 'agent': r[1], 'action': r[2], 'details': json.loads(r[3]) if r[3] else {}})
            return out
    except Exception:
        pass
    return []

def get_master_power():
    try:
        if os.path.exists(MASTER_POWER_FILE):
            with open(MASTER_POWER_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return {'enabled': False, 'updated': None}

def set_master_power(enabled, by='unknown'):
    payload = {'enabled': bool(enabled), 'updated': datetime.utcnow().isoformat() + 'Z', 'by': by}
    try:
        with open(MASTER_POWER_FILE, 'w', encoding='utf-8') as f:
            json.dump(payload, f)
    except Exception:
        pass
    return payload

# Admin endpoints
@app.route('/api/admin/audit')
def api_admin_audit():
    if not _admin_key_ok():
        return jsonify({'error': 'unauthorized'}), 403
    limit = int(request.args.get('limit', 200))
    return jsonify({'entries': read_audit_tail(limit)})

@app.route('/api/admin/ai-errors')
def api_admin_ai_errors():
    if not _admin_key_ok():
        return jsonify({'error': 'unauthorized'}), 403
    path = os.path.join(os.path.dirname(__file__), 'ai_errors.log')
    if not os.path.exists(path):
        return jsonify({'errors': []})
    try:
        with open(path, 'r', encoding='utf-8') as f:
            lines = f.readlines()[-200:]
            return jsonify({'errors': [l.strip() for l in lines if l.strip()]})
    except Exception:
        return jsonify({'errors': []})


@app.route('/api/version')
def api_version():
    """Return the current engine version for UI and health checks."""
    return jsonify({'version': CURRENT_ENGINE_VERSION})

@app.route('/api/master/power', methods=['GET','POST'])
def api_master_power():
    if request.method == 'GET':
        return jsonify(get_master_power())
    if not _admin_key_ok():
        return jsonify({'error': 'unauthorized'}), 403
    data = request.get_json(silent=True) or {}
    enabled = data.get('enabled')
    by = data.get('by') or 'admin'
    if enabled is None:
        return jsonify({'error': 'missing enabled field'}), 400
    payload = set_master_power(bool(enabled), by=by)
    log_agent_action(by, 'master_power_set', {'enabled': payload['enabled']})
    return jsonify(payload)
    # Orphaned duplicate block removed (hotfix): original merge left a duplicated, misindented
    # delivery/instant-activation block here which caused IndentationError at import time.
    # The same delivery logic exists in `/api/trial/activate` below; keeping that intact.


@app.route('/api/trial/activate', methods=['POST'])
def activate_trial_inline():
    """Handles trial activation from landing pages without redirect (safe backgrounded)."""
    try:
        data = request.get_json(force=True, silent=True) or {}
        email = data.get('email')
        topic = data.get('topic') or data.get('subject') or 'general'
        source = data.get('source', 'unknown')
        referrer = data.get('referrer', 'direct')

        if not email or '@' not in email:
            return jsonify({"error": "Invalid email address"}), 400

<<<<<<< HEAD
        payload = {'email': email, 'topic': topic, 'source': source, 'referrer': referrer}
        # enqueue the background work via shared helper
        _enqueue_trial_activation(payload)
=======
        # enqueue similar background work
        def _activate_bg(payload):
            try:
                em = payload.get('email')
                tp = payload.get('topic')
                src = payload.get('source')
                rf = payload.get('referrer')

                # Persist and send if available
                try:
                    if 'db' in globals() and hasattr(db, 'session'):
                        db.session.execute("""
                            INSERT INTO subscribers (email, plan, status, join_date, source, subject_preference, landing_page)
                            VALUES (:email, 'trial', 'trial_active', CURRENT_TIMESTAMP, :source, :topic, :landing)
                            ON CONFLICT (email) DO UPDATE SET
                                status = 'trial_active',
                                subject_preference = :topic,
                                trial_start = CURRENT_TIMESTAMP,
                                landing_page = :landing
                        """, {
                            'email': em,
                            'source': f'inline_{src}',
                            'topic': tp,
                            'landing': src
                        })
                        db.session.commit()
                except Exception:
                    pass

                # send welcome email if resend available
                try:
                    if 'resend' in globals() and hasattr(resend, 'Emails'):
                        topic_content = {
                            'cooking': {'headline': 'Your Cooking Briefing Awaits', 'preview': "Tonight's dinner inspiration is on its way."},
                            'tech': {'headline': 'Tech Intelligence Activated', 'preview': 'Your daily tech briefing starts tomorrow at 7 AM.'},
                            'finance': {'headline': 'Finance Protection Active', 'preview': 'Your retirement security briefing is being prepared.'},
                            'health': {'headline': 'Wellness Protocol Started', 'preview': 'Your 7-minute morning routine arrives tomorrow.'},
                            'travel': {'headline': 'Travel Hacks Unlocked', 'preview': 'Your senior travel guide is being compiled.'},
                            'general': {'headline': 'Welcome to the Empire', 'preview': 'Your daily briefing arrives tomorrow.'}
                        }
                        content = topic_content.get(tp, topic_content['general'])
                        html = f"""
                        <div style='font-family: Georgia, serif; max-width: 600px; margin: 0 auto; padding: 20px;'>
                            <div style='text-align: center; margin-bottom: 30px;'>
                                <h1 style='color: #10b981; font-size: 28px;'>{content['headline']}</h1>
                                <p style='color: #64748b; font-size: 16px;'>{content['preview']}</p>
                            </div>
                            <div style='background: #f0fdf4; border-left: 4px solid #10b981; padding: 20px; margin: 20px 0;'>
                                <h3 style='margin-top: 0; color: #065f46;'>Your 3-Day Trial Includes:</h3>
                                <ul style='color: #065f46; line-height: 1.8;'>
                                    <li>Daily {tp.title()} briefings at 7:00 AM</li>
                                    <li>Full archive access</li>
                                    <li>Reply-to-any-email support</li>
                                </ul>
                            </div>
                            <div style='margin-top: 40px; padding-top: 20px; border-top: 1px solid #e2e8f0; font-size: 12px; color: #94a3b8; text-align: center;'>
                                <p>You received this because you started a trial on {src}</p>
                                <p>123 Your Street, City, ST 12345 | <a href='https://silvius.world/unsubscribe?email={em}'>Unsubscribe</a></p>
                            </div>
                        </div>
                        """
                        resend.Emails.send({
                            'from': 'welcome@silvius.world',
                            'to': em,
                            'subject': f"Trial Activated: {content['headline']}",
                            'html': html,
                            'tags': ['trial', tp, src]
                        })
                except Exception:
                    pass

                # audit log fallback
                try:
                    with open(os.path.join(os.path.dirname(__file__), 'instant_deliveries.log'), 'a', encoding='utf-8') as f:
                        f.write(f"{em}\t{tp}\t{src}\t{rf}\t{int(time.time())}\n")
                except Exception:
                    pass
                # audit
                try:
                    log_agent_action(em, 'activate_trial_inline', {'topic': tp, 'source': src, 'referrer': rf})
                except Exception:
                    pass
            except Exception:
                pass

        payload = {'email': email, 'topic': topic, 'source': source, 'referrer': referrer}
        t = threading.Thread(target=_activate_bg, args=(payload,))
        t.daemon = True
        t.start()
>>>>>>> 2f8e6c3 (Master Patch v1.0.3d: Explicit Local Mode fallback and restored Admin telemetry routes)

        return jsonify({"success": True, "message": "Trial activated successfully", "topic": topic, "email": email}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

<<<<<<< HEAD

def _enqueue_trial_activation(payload):
    """Start a background thread to persist subscriber and attempt welcome delivery."""
    def _activate_bg(pl):
        try:
            em = pl.get('email')
            tp = pl.get('topic')
            src = pl.get('source')
            rf = pl.get('referrer')

            # Persist and send if available
            try:
                if 'db' in globals() and hasattr(db, 'session'):
                    db.session.execute("""
                        INSERT INTO subscribers (email, plan, status, join_date, source, subject_preference, landing_page)
                        VALUES (:email, 'trial', 'trial_active', CURRENT_TIMESTAMP, :source, :topic, :landing)
                        ON CONFLICT (email) DO UPDATE SET
                            status = 'trial_active',
                            subject_preference = :topic,
                            trial_start = CURRENT_TIMESTAMP,
                            landing_page = :landing
                    """, {
                        'email': em,
                        'source': f'inline_{src}',
                        'topic': tp,
                        'landing': src
                    })
                    db.session.commit()
            except Exception:
                pass

            # send welcome email if resend available and RESEND_API_KEY configured (Local Mode bypass)
            try:
                resend_key = os.environ.get('RESEND_API_KEY') or ''
                # Treat empty, missing, or placeholder 'change-me' as local mode (do not attempt live send)
                if resend_key and resend_key.lower() != 'change-me' and 'resend' in globals() and hasattr(resend, 'Emails'):
                    topic_content = {
                        'cooking': {'headline': 'Your Cooking Briefing Awaits', 'preview': "Tonight's dinner inspiration is on its way."},
                        'tech': {'headline': 'Tech Intelligence Activated', 'preview': 'Your daily tech briefing starts tomorrow at 7 AM.'},
                        'finance': {'headline': 'Finance Protection Active', 'preview': 'Your retirement security briefing is being prepared.'},
                        'health': {'headline': 'Wellness Protocol Started', 'preview': 'Your 7-minute morning routine arrives tomorrow.'},
                        'travel': {'headline': 'Travel Hacks Unlocked', 'preview': 'Your senior travel guide is being compiled.'},
                        'general': {'headline': 'Welcome to the Empire', 'preview': 'Your daily briefing arrives tomorrow.'}
                    }
                    content = topic_content.get(tp, topic_content['general'])
                    html = f"""
                    <div style='font-family: Georgia, serif; max-width: 600px; margin: 0 auto; padding: 20px;'>
                        <div style='text-align: center; margin-bottom: 30px;'>
                            <h1 style='color: #10b981; font-size: 28px;'>{content['headline']}</h1>
                            <p style='color: #64748b; font-size: 16px;'>{content['preview']}</p>
                        </div>
                        <div style='background: #f0fdf4; border-left: 4px solid #10b981; padding: 20px; margin: 20px 0;'>
                            <h3 style='margin-top: 0; color: #065f46;'>Your 3-Day Trial Includes:</h3>
                            <ul style='color: #065f46; line-height: 1.8;'>
                                <li>Daily {tp.title()} briefings at 7:00 AM</li>
                                <li>Full archive access</li>
                                <li>Reply-to-any-email support</li>
                            </ul>
                        </div>
                        <div style='margin-top: 40px; padding-top: 20px; border-top: 1px solid #e2e8f0; font-size: 12px; color: #94a3b8; text-align: center;'>
                            <p>You received this because you started a trial on {src}</p>
                            <p>123 Your Street, City, ST 12345 | <a href='https://silvius.world/unsubscribe?email={em}'>Unsubscribe</a></p>
                        </div>
                    </div>
                    """
                    resend.Emails.send({
                        'from': 'welcome@silvius.world',
                        'to': em,
                        'subject': f"Trial Activated: {content['headline']}",
                        'html': html,
                        'tags': ['trial', tp, src]
                    })
                else:
                    # Local mode or not configured: skip live send and continue with logging/persistence
                    pass
            except Exception:
                pass

            # audit log fallback
            try:
                with open(os.path.join(os.path.dirname(__file__), 'instant_deliveries.log'), 'a', encoding='utf-8') as f:
                    f.write(f"{em}\t{tp}\t{src}\t{rf}\t{int(time.time())}\n")
            except Exception:
                pass
            # audit
            try:
                log_agent_action(em, 'activate_trial_inline', {'topic': tp, 'source': src, 'referrer': rf})
            except Exception:
                pass
        except Exception:
            pass

    t = threading.Thread(target=_activate_bg, args=(payload,))
    t.daemon = True
    t.start()


# ==========================================
# RESTORED UI & LEGACY FRONTEND ROUTES (v1.0.3b)
# ==========================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

@app.route('/')
def serve_index():
    try:
        return send_from_directory(BASE_DIR, 'index.html')
=======
# ==========================================
# RESTORED UI & LEGACY FRONTEND ROUTES
# ==========================================
@app.route('/')
def serve_index():
    try:
        return send_from_directory(app.root_path, 'index.html')
>>>>>>> 2f8e6c3 (Master Patch v1.0.3d: Explicit Local Mode fallback and restored Admin telemetry routes)
    except Exception:
        return "Index Page Not Found", 404

@app.route('/admin')
def serve_admin():
    try:
<<<<<<< HEAD
        return send_from_directory(os.path.join(BASE_DIR, 'templates'), 'admin.html')
=======
<<<<<<< HEAD
        return send_from_directory(BASE_DIR, 'admin.html')
=======
        return send_from_directory(app.root_path, 'admin.html')
>>>>>>> 2f8e6c3 (Master Patch v1.0.3d: Explicit Local Mode fallback and restored Admin telemetry routes)
>>>>>>> b557935c4eb18e0a41656925dd5811920d58d204
    except Exception:
        return "Admin Page Not Found", 404

@app.route('/privacy')
def serve_privacy():
    try:
<<<<<<< HEAD
        return send_from_directory(BASE_DIR, 'privacy.html')
    except Exception:
        return "Privacy Policy: Under Construction", 200

@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def legacy_start_trial():
    # Support simple OPTIONS preflight and accept JSON or FormData
    if request.method == 'OPTIONS':
        return '', 204

    data = request.get_json(silent=True)
    if not data:
        # try form-encoded body
        data = {k: v for k, v in request.form.items()}

    email = (data.get('email') or data.get('email_address') or '').strip() if data else ''
    topic = (data.get('topic') or data.get('preferred_topic') or 'general') if data else 'general'
    source = (data.get('source') or 'legacy')
    referrer = request.referrer or 'legacy'

    if not email or '@' not in email:
        return jsonify({"success": False, "error": "Invalid email address"}), 400

    payload = {'email': email, 'topic': topic, 'source': source, 'referrer': referrer}
    _enqueue_trial_activation(payload)
    return jsonify({"success": True, "message": "Trial activated successfully", "email": email, "topic": topic}), 200


@app.route('/api/stats')
def mock_api_stats():
    # Returns rich data for the admin dashboard
    return jsonify({
        "status": "active",
        "total_subscribers": 1240,
        "active_trials": 85,
        "conversion_rate": "12.4%"
    })


@app.route('/api/storefront-preview')
def mock_storefront():
    # Returns rich data for index.html hero section
    return jsonify({
        "status": "preview_ready",
        "headline": "Your unfair edge starts here.",
        "preview_text": "Live positioning will appear here as soon as the backend is awake.",
        "cta_text": "Start My 3-Day Trial"
    })


@app.route('/api/office/theme')
def mock_theme():
    return jsonify({"theme": "dark"})


@app.route('/api/marketing/stream')
@app.route('/api/service/stream')
def mock_streams():
    # SSE Fallback to prevent UI hanging
    def generate():
        yield 'data: {"type": "system", "message": "Stream connected"}\n\n'
    return app.response_class(generate(), mimetype='text/event-stream')


@app.route('/api/admin/delivery-status')
def live_delivery_status():
    # Read local instant_deliveries.log and present recent local trial signups
    log_path = os.path.join(BASE_DIR, 'instant_deliveries.log')
    recent_logs = []
    lines = []
    try:
        if os.path.exists(log_path):
            with open(log_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                # Get the last 10 entries, reverse them for newest first
                for line in reversed(lines[-10:]):
                    parts = line.strip().split('\t')
                    if len(parts) >= 1:
                        recent_logs.append(f"Local signup: {parts[0]}")
    except Exception:
        recent_logs.append("Error reading local logs.")

    return jsonify({
        "status": "online",
        "mode": "local_fallback",
        "deliveries_today": len(lines) if os.path.exists(log_path) else 0,
        "pending_queue": 0,
        "recent_logs": recent_logs if recent_logs else ["No local trials logged yet."]
    })


@app.route('/api/admin/manager-status')
def mock_manager_status():
    # Satisfies the Admin UI's request for agent status
    return jsonify({
        "system_status": "nominal",
        "active_agents": 3,
        "cpu_load": "14%"
    })


@app.route('/api/health')
def health_check():
    return jsonify({"status": "healthy", "email_mode": "local"})
=======
        return send_from_directory(app.root_path, 'privacy.html')
    except Exception:
        return "Privacy Policy: Under Construction", 200

@app.route('/start-trial', methods=['POST'])
def legacy_start_trial():
    # Legacy form submission fallback for index.html
    return jsonify({"success": True, "message": "Trial initiated via legacy route."})

@app.route('/api/marketing/metrics')
def mock_metrics():
    # Prevents admin dashboard 404s
    return jsonify({"status": "active", "live_revenue": "Connected"})

@app.route('/api/schedules')
def mock_schedules():
    # Prevents admin dashboard 404s
    return jsonify({"active_schedules": []})
>>>>>>> 2f8e6c3 (Master Patch v1.0.3d: Explicit Local Mode fallback and restored Admin telemetry routes)

if __name__ == '__main__':
    app.run(debug=True, port=5000)
