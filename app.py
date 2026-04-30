import os
import sqlite3
import threading
import time
import json
import logging
import datetime
import functools
import requests
from flask import (
    Flask,
    request,
    jsonify,
    make_response,
    send_from_directory,
    redirect,
    render_template,
    session,
    send_file,
)
from flask_cors import CORS
# --- Optional third-party feature flags (fail-safe imports) ---
HAS_RESEND = False
HAS_CELERY = False
HAS_REDIS = False

try:
    import resend as _resend_pkg  # optional Resend SDK
    HAS_RESEND = True
except Exception:
    _resend_pkg = None

try:
    from celery import Celery  # optional Celery
    HAS_CELERY = True
except Exception:
    Celery = None

try:
    import redis as _redis_pkg  # optional Redis client
    HAS_REDIS = True
except Exception:
    _redis_pkg = None


# --- App & Logging -------------------------------------------------
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(BASE_DIR, 'empire_customers.db')

app = Flask(__name__, static_folder='')
# Wide-open CORS for admin / API interactions per recovery directive
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)
app.secret_key = os.environ.get('FLASK_SECRET_KEY') or os.environ.get('ADMIN_COOKIE_SECRET') or 'dev-silvius-secret'

CURRENT_ENGINE_VERSION = os.environ.get('CURRENT_ENGINE_VERSION') or "XNS_v1.0.3e | Render Sync Patch"


# --- DB helpers ----------------------------------------------------
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def execute_sql(query, params=(), commit=False, fetch_lastrowid=False):
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(query, params)
        if commit:
            conn.commit()
            if fetch_lastrowid:
                return cur.lastrowid
            return True
        rows = cur.fetchall()
        return rows
    finally:
        try:
            cur.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def query_sql(query, params=(), one=False):
    rows = execute_sql(query, params)
    if one:
        return dict(rows[0]) if rows else None
    return [dict(r) for r in rows]


def fetch_one(query, params=()):
    return query_sql(query, params, one=True)


def scalar(query, params=()):
    row = fetch_one(query, params)
    if row:
        return list(row.values())[0]
    return None


def ensure_basic_tables():
    # Create conservative, compatible schemas used by admin UI and delivery helpers
    try:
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
                verified_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''', commit=True)

        execute_sql('''
            CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                target_email TEXT,
                subject TEXT,
                topic TEXT,
                source TEXT,
                referrer TEXT,
                status TEXT,
                provider_response TEXT,
                timestamp INTEGER,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''', commit=True)

        execute_sql('''
            CREATE TABLE IF NOT EXISTS content_reservoir (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_topic TEXT,
                finished_newsletter TEXT,
                is_used INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''', commit=True)

        # Optional tables used by some admin flows; non-fatal if left empty
        execute_sql('''
            CREATE TABLE IF NOT EXISTS legal_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                article_id INTEGER,
                topic TEXT,
                original_title TEXT,
                display_title TEXT,
                source_url TEXT,
                source_domain TEXT,
                image_mode TEXT,
                text_mode TEXT,
                status TEXT,
                auto_approved INTEGER DEFAULT 0,
                notes TEXT,
                checked_at TEXT,
                approved_at TEXT
            )
        ''', commit=True)

    except Exception as e:
        logger.error('Failed to ensure basic tables: %s', e)


def verify_global_schema():
    """Ensure a comprehensive set of tables exist for the full application.
    This function is idempotent and safe to run at import/startup.
    """
    master_tables = {
        'app_settings': '''
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TEXT
            )
        ''',
        'subscribers': '''
            CREATE TABLE IF NOT EXISTS subscribers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE,
                plan TEXT,
                join_date TEXT,
                last_engaged TEXT,
                status TEXT,
                topic_preference TEXT,
                verified_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''',
        'delivery_logs': '''
            CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                target_email TEXT,
                subject TEXT,
                topic TEXT,
                source TEXT,
                referrer TEXT,
                status TEXT,
                provider_response TEXT,
                timestamp INTEGER,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''',
        'delivery_log': '''
            CREATE TABLE IF NOT EXISTS delivery_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                provider_response TEXT,
                status TEXT,
                article_id INTEGER,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''',
        'content_reservoir': '''
            CREATE TABLE IF NOT EXISTS content_reservoir (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_topic TEXT,
                finished_newsletter TEXT,
                raw_source_data TEXT,
                is_used INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''',
        'legal_reviews': '''
            CREATE TABLE IF NOT EXISTS legal_reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                article_id INTEGER,
                topic TEXT,
                original_title TEXT,
                display_title TEXT,
                source_url TEXT,
                source_domain TEXT,
                image_mode TEXT,
                text_mode TEXT,
                status TEXT,
                auto_approved INTEGER DEFAULT 0,
                notes TEXT,
                checked_at TEXT,
                approved_at TEXT
            )
        ''',
        'agent_audit': '''
            CREATE TABLE IF NOT EXISTS agent_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                agent TEXT,
                task TEXT,
                source TEXT,
                output TEXT,
                compliance INTEGER,
                reason TEXT
            )
        ''',
        'agent_shifts': '''
            CREATE TABLE IF NOT EXISTS agent_shifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT,
                division TEXT,
                specialty TEXT,
                clock_in TEXT,
                clock_out TEXT,
                tasks_count INTEGER DEFAULT 0,
                conversions INTEGER DEFAULT 0,
                performance_score REAL DEFAULT 0,
                status TEXT DEFAULT 'active'
            )
        ''',
        'system_logs': '''
            CREATE TABLE IF NOT EXISTS system_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT,
                message TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''',
    }

    for name, ddl in master_tables.items():
        try:
            execute_sql(ddl, commit=True)
        except Exception as e:
            logger.warning('verify_global_schema failed for %s: %s', name, e)


# Run the schema verifier at import/startup to heal missing tables
try:
    verify_global_schema()
except Exception as _e:
    logger.warning('verify_global_schema initial run failed: %s', _e)


# --- Admin helpers / auth -----------------------------------------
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


# --- Resend client initialization (safe) --------------------------
resend_client = None
if HAS_RESEND and _resend_pkg is not None:
    try:
        _api_key = os.environ.get('RESEND_API_KEY', '')
        if _api_key and hasattr(_resend_pkg, 'Resend'):
            try:
                resend_client = _resend_pkg.Resend(_api_key)
                logger.info('Resend client initialized')
            except Exception as _e:
                logger.warning('Resend client failed to initialize: %s', _e)
        else:
            logger.info('Resend SDK present but no RESEND_API_KEY provided')
    except Exception as _e:
        logger.warning('Resend init failed: %s', _e)
else:
    resend_client = None


# --- Delivery helper ----------------------------------------------
def delivery_agent_send(target_email, subject, html_content):
    """Send email via Resend SDK if available, otherwise fall back to HTTP.
    Always record an entry in `delivery_logs`.
    """
    sender = os.environ.get('SENDER_EMAIL', 'onboarding@resend.dev')
    display = os.environ.get('SENDER_DISPLAY_NAME', 'Silvius Empire')
    api_key = os.environ.get('RESEND_API_KEY', '')

    # Create an initial audit row (best-effort)
    log_id = None
    try:
        log_id = execute_sql(
            """
            INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at)
            VALUES (?, ?, 'pending', ?, CURRENT_TIMESTAMP)
            """,
            (target_email, subject, 'queued'),
            commit=True,
            fetch_lastrowid=True,
        )
    except Exception as e:
        logger.debug('Failed to insert initial delivery log: %s', e)

    # Attempt Resend SDK first if available
    if resend_client:
        try:
            if hasattr(resend_client, 'emails') and hasattr(resend_client.emails, 'send'):
                # SDK call - best-effort
                resp = resend_client.emails.send({
                    'from': f"{display} <{sender}>",
                    'to': target_email,
                    'subject': subject,
                    'html': html_content,
                })
                provider_response = str(resp)
                try:
                    execute_sql(
                        "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                        ('sent', provider_response[:400], log_id),
                        commit=True,
                    )
                except Exception:
                    pass
                return True
        except Exception as e:
            logger.warning('Resend SDK send failed, falling back to HTTP: %s', e)

    # Fallback to HTTP POST to Resend API
    if api_key and api_key.lower() != 'change-me':
        try:
            payload = {
                'from': f"{display} <{sender}>",
                'to': target_email,
                'subject': subject,
                'html': html_content,
            }
            headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}
            r = requests.post('https://api.resend.com/emails', json=payload, headers=headers, timeout=15)
            status = 'sent' if r.ok else 'failed'
            prov = f"{r.status_code}:{(r.text or '')[:400]}"
            try:
                execute_sql(
                    "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                    (status, prov, log_id),
                    commit=True,
                )
            except Exception:
                pass
            return r.ok
        except Exception as e:
            logger.error('HTTP send to Resend failed: %s', e)
            try:
                execute_sql(
                    "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                    ('failed', str(e)[:400], log_id),
                    commit=True,
                )
            except Exception:
                pass
            return False

    # Simulation / no key
    try:
        sim_resp = f"SIMULATED - {datetime.datetime.utcnow().isoformat()}"
        execute_sql(
            "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
            ('simulated', sim_resp[:400], log_id),
            commit=True,
        )
    except Exception:
        pass
    logger.info('[SIMULATION] Would have sent email to %s', target_email)
    return True


# --- Trial activation (durable fallback) -------------------------
def _enqueue_trial_activation(payload):
    em = (payload.get('email') or '').strip()
    tp = (payload.get('topic') or 'general')
    src = payload.get('source', 'legacy')
    rf = payload.get('referrer', '')

    # Persist to delivery_logs for durable auditing
    try:
        execute_sql(
            "INSERT INTO delivery_logs (email, topic, source, referrer, timestamp, created_at) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (em, tp, src, rf, int(time.time())),
            commit=True,
        )
    except Exception as e:
        print(f"DB Error: {e}")

    # Attempt live send (best-effort) — render premium template and send
    try:
        mock_content = "<p>Live positioning and spatial intelligence will appear here as the backend awakens.</p>"
        try:
            # Rendering templates from a background thread requires an application context
            with app.app_context():
                html_body = render_template('newsletter_premium.html', topic=tp, user_email=em, main_content=mock_content)
        except Exception as e:
            logger.warning('Template render failed, falling back to simple HTML: %s', e)
            html_body = "<p>Welcome to Silvius.</p>"

        subject = f"Silvius Intel: {tp.capitalize()}"
        try:
            delivery_agent_send(em, subject, html_body)
        except Exception as e:
            logger.warning('delivery_agent_send failed: %s', e)
    except Exception:
        pass


# --- Routes (subset pulled from the full backup to restore Admin UI) ---
@app.route('/')
def index():
    try:
        return send_from_directory(app.root_path, 'index.html')
    except Exception:
        return send_from_directory(os.path.join(app.root_path, 'templates'), 'index.html')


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
    now = datetime.datetime.utcnow().isoformat() + 'Z'
    try:
        try:
            existing = fetch_one('SELECT id FROM subscribers WHERE email = ?', (email,))
            if existing:
                execute_sql('UPDATE subscribers SET plan = ?, last_engaged = ?, topic_preference = ? WHERE email = ?', (plan, now, preferred_topic, email), commit=True)
            else:
                execute_sql('INSERT INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference) VALUES (?, ?, ?, ?, ?, ?)', (email, plan, now, now, 'trial', preferred_topic), commit=True)
        except sqlite3.Error as db_err:
            logger.error('Database error during start_trial: %s', db_err)
            return jsonify({'ok': False, 'error': 'database_error', 'detail': str(db_err)}), 500

        # Durability: record delivery/log and enqueue background send
        payload = {'email': email, 'topic': preferred_topic, 'source': data.get('source', 'legacy'), 'referrer': data.get('referrer', '')}
        try:
            t = threading.Thread(target=_enqueue_trial_activation, args=(payload,))
            t.daemon = True
            t.start()
        except Exception:
            _enqueue_trial_activation(payload)

        return jsonify({'ok': True, 'email': email, 'plan': plan}), 200
    except Exception as e:
        logger.exception('start-trial failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500


@app.route('/api/admin/delivery-status')
@require_admin_key
def admin_delivery_status():
    recent = []
    total = 0
    try:
        try:
            rows = execute_sql('SELECT target_email, email, subject, status, created_at FROM delivery_logs ORDER BY id DESC LIMIT 25') or []
        except sqlite3.Error as db_err:
            logger.error('Database read failed in admin_delivery_status: %s', db_err)
            return jsonify({'status': 'error', 'message': 'database_error', 'recent': [], 'deliveries_total': 0}), 500

        for r in rows:
            try:
                # r may be a sqlite3.Row
                recent.append(f"{r[0] or r['email'] or ''} | {r['subject'] or ''} | {r['status'] or ''} | {r['created_at'] or ''}")
            except Exception:
                recent.append(str(r))

        try:
            total_row = execute_sql('SELECT COUNT(1) FROM delivery_logs')
            total = total_row[0][0] if total_row and len(total_row) and len(total_row[0]) else 0
        except sqlite3.Error as db_err:
            logger.error('Count query failed in admin_delivery_status: %s', db_err)
            total = 0
    except Exception as e:
        recent.append(f"Error reading delivery logs: {e}")

    return jsonify({'status': 'online', 'mode': 'durable_sqlite', 'deliveries_total': int(total or 0), 'recent': recent})


@app.route('/api/health')
def health_check():
    return jsonify({'status': 'healthy', 'engine_version': CURRENT_ENGINE_VERSION})


@app.route('/api/billing/simulate-frontend', methods=['POST', 'OPTIONS'])
def api_billing_simulate_frontend():
    if request.method == 'OPTIONS':
        return make_response('', 200)
    try:
        payload = request.get_json(silent=True) or {}
    except Exception:
        payload = {}
    email = (payload.get('email') or '').strip().lower()
    if email != 'uubjin@gmail.com':
        return jsonify({'error': 'unauthorized', 'reason': 'simulator restricted'}), 403
    plan = (payload.get('tier') or payload.get('plan') or 'premium').strip().lower()
    now = datetime.datetime.utcnow().isoformat() + 'Z'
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


# --- Global error handlers (safety net) ---------------------------
@app.errorhandler(404)
def handle_404(err):
    logger.debug('404 handled: %s', err)
    return jsonify({"status": "mock", "message": "Endpoint not yet implemented", "data": []}), 404


@app.errorhandler(500)
def handle_500(err):
    # err may be an Exception or HTTPException; log and return safe JSON
    try:
        logger.exception('Unhandled exception: %s', err)
    except Exception:
        logger.error('Unhandled exception (logging failed)')
    return jsonify({"success": False, "error": "Internal system recovered safely.", "details": str(err)}), 500


if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))
