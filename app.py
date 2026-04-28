from flask import Flask, request, send_from_directory, jsonify, abort
import os
import threading
import time
import json
from datetime import datetime

app = Flask(__name__, static_folder='')

# Engine version (vaulted/experimental workflows rely on this variable)
CURRENT_ENGINE_VERSION = os.environ.get('CURRENT_ENGINE_VERSION') or "XNS_v1.0.3a | Experimental Canvas"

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
            nm = payload.get('name')
            subj = payload.get('subject')
            inum = payload.get('issue_number')
            lv = payload.get('landing_version')

            persisted = False
            sent = False

            # Persist to DB if available
            try:
                if 'db' in globals() and hasattr(db, 'session'):
                    db.session.execute("""
                        INSERT INTO subscribers (email, name, plan, status, join_date, source, subject_preference, landing_version)
                        VALUES (:email, :name, 'trial', 'trial_active', CURRENT_TIMESTAMP, 'instant_landing', :subject, :version)
                        ON CONFLICT (email) DO UPDATE SET
                            status = 'trial_active',
                            subject_preference = :subject,
                            landing_version = :version,
                            trial_start = CURRENT_TIMESTAMP
                    """, {
                        'email': em,
                        'name': nm,
                        'subject': subj,
                        'version': lv
                    })
                    db.session.commit()
                    persisted = True
            except Exception:
                persisted = False

            # Send email via Resend if available
            try:
                if 'resend' in globals() and hasattr(resend, 'Emails'):
                    content_map = {
                        'cooking': {'headline': "The Sunday Dinner Secret", 'body': "Full recipe and technique...", 'cta': "Get 3 more days free"},
                        'tech': {'headline': "Your Phone Is Listening (Here's the Fix)", 'body': "Step-by-step security...", 'cta': "Protect your device"},
                        'finance': {'headline': "The $2,400 Social Security Mistake", 'body': "Full breakeven analysis...", 'cta': "Maximize your benefits"},
                        'health': {'headline': "The 7-Minute Arthritis Relief", 'body': "Complete morning protocol...", 'cta': "Continue wellness plan"},
                        'travel': {'headline': "The Hidden Senior Travel Hack", 'body': "Booking calendar...", 'cta': "Plan your trip"}
                    }
                    content = content_map.get(subj, content_map['cooking'])
                    resend.Emails.send({
                        "from": "today@silvius.world",
                        "to": em,
                        "subject": f"Issue #{inum}: {content['headline']}",
                        "html": f"<div><h1>{content['headline']}</h1><p>Dear {nm}, {content['body']}</p></div>",
                        "tags": ["trial", subj, lv, f"issue_{inum}"]
                    })
                    sent = True
            except Exception:
                sent = False

            # Fallback logging
            try:
                with open(os.path.join(os.path.dirname(__file__), 'instant_deliveries.log'), 'a', encoding='utf-8') as f:
                    f.write(f"{em}\t{subj}\t{inum}\t{lv}\t{sent}\t{int(time.time())}\n")
            except Exception:
                pass

        # Write an audit entry for the instant delivery
        try:
            log_agent_action(payload.get('email'), 'instant_deliver', {
                'issue_number': payload.get('issue_number'),
                'landing_version': payload.get('landing_version')
            })
        except Exception:
            pass

        except Exception:
            pass

    payload = {
        'email': email,
        'name': name,
        'subject': subject,
        'issue_number': issue_number,
        'landing_version': landing_version
    }

    thread = threading.Thread(target=_background_work, args=(payload,))
    thread.daemon = True
    thread.start()

    # Immediate, non-blocking response
    return jsonify({
        "success": True,
        "message": "Trial activated; delivery enqueued",
        "issue_number": issue_number,
        "sent": False,
        "persisted": False,
        "subject": subject
    })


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

        return jsonify({"success": True, "message": "Trial activated successfully", "topic": topic, "email": email}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

if __name__ == '__main__':
    app.run(debug=True, port=5000)
