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
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session, send_file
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


def send_welcome_email(target_email):
    api_key = os.environ.get('RESEND_API_KEY')
    sender = os.environ.get('SENDER_EMAIL', 'hello@silvius.world')
    
    if not api_key:
        logger.warning(f"Simulation: Would have sent welcome email to {target_email} (RESEND_API_KEY missing)")
        return False
        
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json'
    }
    
    payload = {
        "from": sender,
        "to": target_email,
        "subject": "Welcome to the Newsletter Empire",
        "html": "<strong>Your unfair edge starts here.</strong><br><br>Welcome to the inner circle."
    }
    
    try:
        # 10 second timeout to prevent blocking WSGI workers
        response = requests.post('https://api.resend.com/emails', headers=headers, json=payload, timeout=10)
        response.raise_for_status()
        logger.info(f"Successfully sent welcome email to {target_email}")
        return True
    except Exception as e:
        logger.error(f"Failed to send welcome email via Resend: {e}")
        return False


# Routes
@app.route('/')
def index():
    try:
        return send_from_directory(app.root_path, 'index.html')
    except Exception:
        return send_from_directory(os.path.join(app.root_path, 'templates'), 'index.html')

@app.route('/api/health')
def api_health():
    # Lightweight health check used by load balancers and diagnostics.
    try:
        return jsonify({'ok': True, 'status': MASTER_STATUS, 'engine': ENGINE_STATE, 'db_path': DB_PATH}), 200
    except Exception:
        return jsonify({'ok': False}), 500


@app.route('/admin')
@app.route('/command-center')
def serve_admin_dashboard():
    key = request.args.get('key')
    if key != 'empire_master_key_2026':
        return "Unauthorized. Invalid Admin Key.", 403
    if os.path.exists(os.path.join(app.template_folder, 'admin.html')):
        return render_template('admin.html')
    if os.path.exists('admin.html'):
        return send_file('admin.html')
    if os.path.exists('Admin007X$.html'):
        return send_file('Admin007X$.html')
    return "System Error: Admin dashboard template not found.", 404


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        tier = request.form.get('tier', 'premium')
        if email:
            try:
                execute_sql("INSERT OR IGNORE INTO subscribers (email, status, plan) VALUES (?, 'pending', ?)", (email, tier), commit=True)
            except Exception:
                logger.debug('Failed to upsert subscriber from /signup', exc_info=True)
        square_links = {
            'starter': 'https://checkout.square.site/merchant/STARTER-LINK-HERE',
            'standard': 'https://checkout.square.site/merchant/STANDARD-LINK-HERE',
            'premium': 'https://checkout.square.site/merchant/PREMIUM-LINK-HERE'
        }
        return redirect(square_links.get(tier, square_links['premium']))
    return render_template('signup.html')


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    data = request.get_json(silent=True) or (request.form.to_dict() if request.form else {}) or {}
    def _safe_strip(v):
        try:
            if isinstance(v, str):
                return v.strip()
            if v is None:
                return ''
            return str(v).strip()
        except Exception:
            return ''
    email = (_safe_strip(data.get('email') or '')).lower()
    if not email or '@' not in email:
        return jsonify({"error": "Email required"}), 400
    expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    plan = f'Free Trial (Expires: {expiry})'
    preferred_topic = _safe_strip(data.get('preferred_topic') or data.get('topic') or '') or 'General'
    now = _utc_now_iso()
    try:
        existing = fetch_one('SELECT id FROM subscribers WHERE email = ?', (email,))
        if existing:
            execute_sql('UPDATE subscribers SET plan = ?, last_engaged = ?, topic_preference = ? WHERE email = ?', (plan, now, preferred_topic, email), commit=True)
        else:
            execute_sql('INSERT INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference) VALUES (?, ?, ?, ?, ?, ?)', (email, plan, now, now, 'trial', preferred_topic), commit=True)
        # Re-injected welcome email trigger
        try:
            send_welcome_email(email)
        except Exception:
            logger.debug('send_welcome_email failed', exc_info=True)

        return jsonify({'ok': True, 'email': email, 'plan': plan}), 200
    except Exception as e:
        logger.exception('start-trial failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500


@app.route('/api/stats', methods=['GET', 'OPTIONS'])
def api_stats():
    # Stub to silence frontend polling 404s
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'subscribers': 0, 'active_users': 0, 'status': 'online'}), 200


@app.route('/api/office/theme', methods=['GET', 'OPTIONS'])
def api_office_theme():
    # Stub to silence theme polling 404s
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'theme': OFFICE_THEME}), 200


@app.route('/api/storefront-preview', methods=['GET', 'OPTIONS'])
def api_storefront_preview():
    # Stub to silence preview polling 404s
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'html': '<p>Preview unavailable</p>'}), 200


@app.route('/api/billing/simulate-frontend', methods=['POST', 'OPTIONS'])
def api_billing_simulate_frontend():
    if request.method == 'OPTIONS':
        return make_response('', 200)
    try:
        payload = request.get_json(silent=True) or {}
    except Exception:
        payload = {}
    email = (payload.get('email') or '').strip().lower()
    tier = (payload.get('tier') or payload.get('plan') or 'premium').strip().lower()
    if email != 'uubjin@gmail.com':
        return jsonify({'error': 'unauthorized', 'reason': 'simulator restricted'}), 403
    plan = tier
    now = _utc_now_iso()
    try:
        existing = fetch_one('SELECT id FROM subscribers WHERE email = ?', (email,))
        if existing:
            execute_sql('UPDATE subscribers SET plan = ?, status = ?, last_engaged = ?, verified_at = ? WHERE email = ?', (plan, 'active', now, now, email), commit=True)
        else:
            execute_sql('INSERT INTO subscribers (email, plan, join_date, last_engaged, status, verified_at) VALUES (?, ?, ?, ?, ?, ?)', (email, plan, now, now, 'active', now), commit=True)
        return jsonify({'ok': True, 'simulated': True, 'email': email, 'plan': plan, 'new_plan': plan}), 200
    except Exception as e:
        logger.exception('simulate-frontend failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500


# Ensure basic DB tables exist at import time for WSGI deployments (like Render)
try:
    ensure_basic_tables()
    logger.info('Successfully auto-initialized basic tables on import.')
except Exception as e:
    logger.error(f'Failed to auto-init basic tables on import: {e}')

if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))