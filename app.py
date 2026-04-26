"""Silvius web app (cleaned merge)

This is a conservative, merged version of the previous `app.py` intended
to restore the canonical API endpoints while preserving database helpers
and admin checks. A conflicted snapshot was saved to `merge_baks/app_conflicted.py`.

If you need a more feature-complete merge (preserving all auxiliary helpers),
compare `merge_baks/*` and reintroduce helpers as needed.
"""

import os
import sqlite3
import datetime
import logging
import re
import requests
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session, send_file, abort
from flask_cors import CORS
import functools


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('silvius')


DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')


app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'default-dev-secret-do-not-use-in-production')

# NOTE: previous import-time call to ensure_basic_tables() removed from here
# and moved to the end of the file after the function definitions so the
# function is defined before it is invoked (prevents NameError on import).

MASTER_STATUS = 'active'
ENGINE_STATE = 'ONLINE'
DIVISION_STATUS = {'6': 'active', '2': 'active', '9': 'active'}
FACTORY_ENABLED = True
OFFICE_THEME = (os.environ.get('OFFICE_THEME') or 'General Market Radar').strip() or 'General Market Radar'


def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def execute_sql(query, params=(), commit=False):
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        if commit:
            conn.commit()
        return cursor.lastrowid


def query_sql(query, params=(), one=False):
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        rows = cursor.fetchall()
        if one:
            return dict(rows[0]) if rows else None
        return [dict(r) for r in rows]


def scalar(query, params=()):
    row = query_sql(query, params, one=True)
    if row:
        return list(row.values())[0]
    return None


def fetch_one(query, params=()):
    return query_sql(query, params, one=True)


def ensure_basic_tables():
    execute_sql('''
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
    ''', commit=True)
    execute_sql('''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE,
            plan TEXT,
            join_date TEXT,
            last_engaged TEXT,
            status TEXT,
            topic_preference TEXT,
            verified_at TEXT
        )
    ''', commit=True)
    execute_sql('''
        CREATE TABLE IF NOT EXISTS delivery_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_email TEXT,
            subject TEXT,
            status TEXT,
            provider_response TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''', commit=True)


def current_admin_api_key():
    return (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY') or '').strip()


def _admin_key_valid(req):
    configured = current_admin_api_key()
    if not configured:
        return False
    header_key = (req.headers.get('X-Admin-Key') or '').strip()
    auth_header = (req.headers.get('Authorization') or '').strip()
    bearer_key = auth_header.split(' ', 1)[1].strip() if auth_header.lower().startswith('bearer ') else ''
    return header_key == configured or bearer_key == configured


def require_admin_key(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        if request.method == 'OPTIONS':
            return make_response('', 200)
        if session.get('admin_authenticated'):
            return func(*args, **kwargs)
        if not _admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        return func(*args, **kwargs)

    return wrapper


def evaluate_content_compliance(topic, original_title='', source_url='', html_content=''):
    # Conservative stub used in absence of agents package.
    return {'status': 'pending_manual', 'auto_approved': 0, 'notes': 'Stubbed compliance check.'}


def record_legal_review(article_id, review):
    try:
        execute_sql('''INSERT INTO legal_reviews (article_id, topic, original_title, display_title, source_url, source_domain, image_mode, text_mode, status, auto_approved, notes, checked_at, approved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (int(article_id), str(review.get('topic') or ''), str(review.get('original_title') or ''), str(review.get('display_title') or ''), str(review.get('source_url') or ''), str(review.get('source_domain') or ''), str(review.get('image_mode') or ''), str(review.get('text_mode') or ''), str(review.get('status') or 'pending_manual'), int(review.get('auto_approved') or 0), str(review.get('notes') or ''), str(review.get('checked_at') or _utc_now_iso()), str(review.get('approved_at') or '')), commit=True)
    except Exception:
        logger.debug('Failed to store legal review', exc_info=True)

<<<<<<< HEAD

# --- Restored: Background Worker Bridge for Celery/Agents ---
def delivery_agent_send(target_email, subject, html):
    """
    Bridge for Celery/agent tasks to send email via Resend and log to delivery_logs.
    Returns True if sent, False otherwise.
    """
    api_key = os.environ.get('RESEND_API_KEY')
    sender = os.environ.get('SENDER_EMAIL', 'hello@silvius.world')
    if not api_key:
        logger.warning(f"Simulation: Would have sent agent email to {target_email} (RESEND_API_KEY missing)")
        execute_sql('''INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)''',
                    (target_email, subject, 'simulated', 'no RESEND_API_KEY'), commit=True)
        return False
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json'
    }
    payload = {
        "from": sender,
        "to": target_email,
        "subject": subject,
        "html": html
    }
    try:
        import requests
        response = requests.post('https://api.resend.com/emails', headers=headers, json=payload, timeout=10)
        response.raise_for_status()
        logger.info(f"Agent sent email to {target_email} via Resend")
        execute_sql('''INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)''',
                    (target_email, subject, 'sent', response.text[:500]), commit=True)
        return True
    except Exception as e:
        logger.error(f"Agent failed to send email via Resend: {e}")
        execute_sql('''INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)''',
                    (target_email, subject, 'error', str(e)), commit=True)
        return False


# --- Restored: Admin/Agent Routing Endpoints ---
from flask import abort

@app.route('/api/admin/resend-welcome', methods=['POST'])
@require_admin_key
def admin_resend_welcome():
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    if not email or '@' not in email:
        return jsonify({'error': 'Email required'}), 400
    subject = "Welcome to the Newsletter Empire"
    html = "<strong>Your unfair edge starts here.</strong><br><br>Welcome to the inner circle."
    sent = delivery_agent_send(email, subject, html)
    return jsonify({'ok': bool(sent), 'email': email, 'subject': subject}), 200

# Example: internal simulation endpoint (for agent testing)
@app.route('/api/agent/simulate-delivery', methods=['POST'])
def agent_simulate_delivery():
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    subject = data.get('subject') or 'Simulated Delivery'
    html = data.get('html') or '<p>Simulated content.</p>'
    # No admin key required for simulation, but log as 'simulated'
    logger.info(f"Simulating agent delivery to {email}")
    execute_sql('''INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)''',
                (email, subject, 'simulated', 'agent simulation'), commit=True)
    return jsonify({'ok': True, 'email': email, 'subject': subject, 'simulated': True}), 200


def send_welcome_email(target_email):
=======
# --- Restored: Background Worker Bridge for Celery/Agents ---
def delivery_agent_send(target_email, subject, html):
    """
    Bridge for Celery/agent tasks to send email via Resend and log to delivery_logs.
    Returns True if sent, False otherwise.
    """
>>>>>>> b3171251f6b2671489fe934cb93488ae3c7aea39
    api_key = os.environ.get('RESEND_API_KEY')
    sender = os.environ.get('SENDER_EMAIL', 'hello@silvius.world')
    if not api_key:
        logger.warning(f"Simulation: Would have sent agent email to {target_email} (RESEND_API_KEY missing)")
        execute_sql('''INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)''',
                    (target_email, subject, 'simulated', 'no RESEND_API_KEY'), commit=True)
        return False
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json'
    }
    payload = {
        "from": sender,
        "to": target_email,
        "subject": subject,
        "html": html
    }
    try:
        import requests
        response = requests.post('https://api.resend.com/emails', headers=headers, json=payload, timeout=10)
        response.raise_for_status()
        logger.info(f"Agent sent email to {target_email} via Resend")
        execute_sql('''INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)''',
                    (target_email, subject, 'sent', response.text[:500]), commit=True)
        return True
    except Exception as e:
        logger.error(f"Agent failed to send email via Resend: {e}")
        execute_sql('''INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)''',
                    (target_email, subject, 'error', str(e)), commit=True)
        return False

# --- Restored: Admin/Agent Routing Endpoints ---

@app.route('/api/admin/resend-welcome', methods=['POST'])
@require_admin_key
def admin_resend_welcome():
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    if not email or '@' not in email:
        return jsonify({'error': 'Email required'}), 400
    subject = "Welcome to the Newsletter Empire"
    html = "<strong>Your unfair edge starts here.</strong><br><br>Welcome to the inner circle."
    sent = delivery_agent_send(email, subject, html)
    return jsonify({'ok': bool(sent), 'email': email, 'subject': subject}), 200

# Example: internal simulation endpoint (for agent testing)
@app.route('/api/agent/simulate-delivery', methods=['POST'])
def agent_simulate_delivery():
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip().lower()
    subject = data.get('subject') or 'Simulated Delivery'
    html = data.get('html') or '<p>Simulated content.</p>'
    # No admin key required for simulation, but log as 'simulated'
    logger.info(f"Simulating agent delivery to {email}")
    execute_sql('''INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)''',
                (email, subject, 'simulated', 'agent simulation'), commit=True)
    return jsonify({'ok': True, 'email': email, 'subject': subject, 'simulated': True}), 200

# ...existing code...
