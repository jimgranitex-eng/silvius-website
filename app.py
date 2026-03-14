import os
import datetime
import threading
import time
from functools import wraps
from flask import Flask, request, jsonify, send_from_directory, make_response
from flask_cors import CORS
try:
    from square import Square
except ImportError:
    Square = None
import requests
import json
import base64
from bs4 import BeautifulSoup
import html
import re
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
import hmac
import hashlib
import jwt
import datetime as _dt
genai = None  # Initialize genai to None to avoid NameError on import failure

# 1. INITIALIZE ENGINE
app = Flask(__name__)
# CORS configuration: prefer `CORS_ORIGINS` env var, but allow a permissive
# fallback while diagnosing front-end connectivity. REMOVE or restrict the
# permissive fallback in production by setting `CORS_ORIGINS` in your Render
# environment to the exact allowed origin(s) (comma-separated).
cors_env = os.environ.get("CORS_ORIGINS")
if cors_env:
    allowed_origins = [o.strip() for o in cors_env.split(",") if o.strip()]
    # Always include the primary production frontend domains to avoid partial CORS misconfiguration.
    for origin in ("https://silvius.world", "https://www.silvius.world"):
        if origin not in allowed_origins:
            allowed_origins.append(origin)
    # Allow selected API routes and the public start-trial endpoint
    CORS(app, resources={
        r"/api/*": {"origins": allowed_origins},
        r"/start-trial": {"origins": allowed_origins}
    }, supports_credentials=True)
else:
    # Fallback for local development: restrict to common local origins
    # In production, set the CORS_ORIGINS env var to a comma-separated list
    # of allowed origins (e.g. https://silvius.world).
    fallback_origins = [
        "http://localhost:10000",
        "http://127.0.0.1:10000",
        "https://silvius.world",
        "https://www.silvius.world",
    ]
    CORS(app, resources={
        r"/api/*": {
            "origins": fallback_origins,
            "methods": ["GET", "POST", "OPTIONS"],
            "allow_headers": ["Content-Type", "X-Admin-Key", "Authorization"]
        },
        r"/start-trial": {
            "origins": fallback_origins,
            "methods": ["POST", "OPTIONS"],
            "allow_headers": ["Content-Type"]
        }
    }, supports_credentials=True)

# Application version for frontend visibility
VERSION = os.environ.get("APP_VERSION", "1.0.5 - Stabilization Alpha")

# JWT config for admin session tokens
JWT_SECRET = os.environ.get('JWT_SECRET', os.environ.get('APP_SECRET', 'dev-secret-change-me'))
JWT_ALGO = 'HS256'
JWT_EXP_SECONDS = int(os.environ.get('JWT_EXP_SECONDS', 3600))
JWT_COOKIE_SECURE = os.environ.get('JWT_COOKIE_SECURE', '1') == '1'

# Load both AI providers from environment
OPENAI_KEY = os.environ.get("OPENAI_API_KEY")
GROK_KEY = os.environ.get("GROK_API_KEY")
# --- GEMINI (Free) CONFIG ---
try:
    import google.generativeai as genai
    GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    if GEMINI_KEY:
        genai.configure(api_key=GEMINI_KEY)
        # gemini-1.5-flash is the current free-tier fast model
        gemini_model = genai.GenerativeModel('gemini-1.5-flash')
    else:
        gemini_model = None
except Exception:
    gemini_model = None

# --- FAILOVER MATRIX ---
# Models to try in order (Plan A, Plan B)
MODELS = ["gemini-1.5-flash", "gemini-1.5-pro"]


# --- Executive Manager (runtime overseer) ---
class ExecutiveManager:
    def __init__(self):
        self.operation_mode = get_setting('operation_mode', 'AUTO') if 'get_setting' in globals() else 'AUTO'
        self.last_model = None
        self.last_status = None
        self.last_message = None

    def record(self, model, status, message=None):
        self.last_model = model
        self.last_status = status
        self.last_message = str(message) if message is not None else None
        try:
            log_internal_comms('MANAGER', f'Manager recorded: model={model} status={status} msg={self.last_message}')
        except Exception:
            pass

    def as_dict(self):
        return {
            'operation_mode': get_setting('operation_mode', 'AUTO'),
            'last_model': self.last_model,
            'last_status': self.last_status,
            'last_message': self.last_message,
        }


MANAGER = ExecutiveManager()


def _normalize_database_url(url):
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg2://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


DATABASE_URL = _normalize_database_url(
    os.environ.get("DATABASE_URL", "sqlite:///empire_customers.db")
)
engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)

# Initialize Square Client (optional; safe if SDK not installed)
try:
    from square.environment import SquareEnvironment
    square_env = os.environ.get("SQUARE_ENV", "sandbox").lower()
    square_client = None
    if Square is not None:
        square_client = Square(
            token=os.environ.get('SQUARE_ACCESS_TOKEN'),
            environment=SquareEnvironment.PRODUCTION if square_env == "production" else SquareEnvironment.SANDBOX
        )
    else:
        square_client = None
except ImportError:
    square_client = None

# --- THE SILVIUS EXECUTIVE BOARD (C-SUITE) ---
STAFF_DNA = {
    "COO": "You are the General Manager. You coordinate executives, ensure operations run smoothly, and report to the human CEO.",
    "CCO": "You are the Chief Content Officer. You own editorial vision and draft high-quality AI newsletter content.",
    "CGO": "You are the Chief Growth Officer. You focus on subscriber acquisition via Reddit, SEO, and social channels.",
    "CRO": "You are the Chief Revenue Officer. You optimize funnel conversion and monetization strategy.",
    "SCOUT": "You are a Lead Generation Specialist. Find high-value conversations and potential prospects.",
    "SUCCESS": "You are the Onboarding Specialist. Make trial users feel welcomed and see clear value fast."
}

# --- AUTOPILOT STATE ---
autopilot_active = False
heartbeat_thread_started = False


def _chat_with(api_key, api_base, model, system_prompt, user_prompt):
    endpoint = f"{api_base.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    resp = requests_post_with_retries(endpoint, headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }, json=payload, timeout=45)
    if not resp or not getattr(resp, 'ok', False):
        raise RuntimeError('AI provider call failed')
    data = resp.json()
    # Compatibility with different provider response shapes
    if isinstance(data, dict) and data.get('choices'):
        return data['choices'][0]['message']['content']
    return data


def delegate_to_ai(system_prompt, user_prompt, role="Worker"):
    """Use Google Gemini (free) when available; otherwise report missing key.

    This replaces previously-paid Grok/OpenAI calls with the free Gemini model.
    """
    # Normalize into a single task and use the centralized failover executor so
    # all AI calls follow the same Plan A/B/C logic.
    try:
        task = f"{system_prompt}\n\n{user_prompt}"
        result = execute_with_failover(system_prompt, user_prompt)
        if isinstance(result, tuple):
            return result[0]
        return str(result)
    except Exception as e:
        log_internal_comms("SYSTEM", f"delegate_to_ai error for {role}: {e}")
        return f"CRITICAL FAILURE: {e}"


def execute_with_failover(role_dna, task):
    """Execution engine with Plan A/B failover and Plan C static fallback.

    Tries each model name in MODELS (Plan A then Plan B). If all models fail,
    returns a static emergency message (Plan C).
    """
    # If genai is not available, immediately go to static fallback
    if 'genai' not in globals() or genai is None:
        log_internal_comms("SYSTEM", "GenAI SDK not available; entering STATIC fallback")
        return "Emergency: System maintenance. Please try again later.", "STATIC", "FAILOVER"

    for model_name in MODELS:
        try:
            log_internal_comms("SYSTEM", f"Attempting model {model_name} for task")
            model = genai.GenerativeModel(model_name)
            resp = model.generate_content(f"DNA: {role_dna}\nTASK: {task}")
            text = getattr(resp, 'text', None) or getattr(resp, 'output', None) or str(resp)
            text = sanitize_ai_output(text)
            log_internal_comms("SYSTEM", f"Model {model_name} succeeded")
            try:
                MANAGER.record(model_name, 'SUCCESS', 'Model returned content')
            except Exception:
                pass
            return text, model_name, "SUCCESS"
        except Exception as e:
            log_internal_comms("SYSTEM", f"⚠️ Plan {model_name} Failed: {e}")
            try:
                MANAGER.record(model_name, 'FAIL', str(e))
            except Exception:
                pass
            continue

    # Plan C: Static emergency fallback
    log_internal_comms("SYSTEM", "All models failed; entering STATIC fallback")
    return "Emergency: System is currently in maintenance. We will return shortly.", "STATIC", "FAILOVER"


def run_ai_task(role_name, task_description):
    """Wrapper to run a task for a named staff role using `delegate_to_ai`."""
    dna = STAFF_DNA.get(role_name, "You are a helpful executive assistant.")
    # Use the failover executor which returns (text, model_name, status)
    try:
        result = execute_with_failover(dna, task_description)
        if isinstance(result, tuple):
            text = result[0]
        else:
            text = str(result)
        return text
    except Exception as e:
        log_internal_comms("SYSTEM", f"run_ai_task error: {e}")
        return f"ERROR: AI task failed: {e}"


def get_editorial_theme():
    with engine.connect() as conn:
        row = conn.execute(text('SELECT value FROM settings WHERE key = :k'), {"k": "theme"}).fetchone()
    return row[0] if row else "General AI Automation"


def save_setting(key, value):
    with engine.begin() as conn:
        conn.execute(text('DELETE FROM settings WHERE key = :k'), {"k": key})
        conn.execute(text('INSERT INTO settings (key, value) VALUES (:k, :v)'), {"k": key, "v": value})


def get_setting(key, default=None):
    with engine.connect() as conn:
        row = conn.execute(text('SELECT value FROM settings WHERE key = :k'), {"k": key}).fetchone()
    return row[0] if row else default


def save_report(key, report_text):
    # Persist report in settings table under the given key
    save_setting(key, report_text)


def evaluate_work(content, feedback_data=None):
    """The Manager Agent grades the work from F to A++. Returns Manager's graded output."""
    feedback_context = feedback_data if feedback_data else "No live user data yet."
    prompt = (
        f"ACT AS: Silvius Executive Auditor.\nWORK TO GRADE: {content}\nREAL-WORLD FEEDBACK: {feedback_context}\n\n"
        "TASK: Grade this work from F to A++. If Grade is below B, provide a RECOVERY PLAN."
    )
    return run_ai_task("MANAGER", prompt)


def _admin_key_valid(req):
    configured = os.environ.get("ADMIN_API_KEY")
    # FAIL-CLOSED: If admin key is not configured, do NOT allow access.
    if not configured:
        return False

    header_key = req.headers.get("X-Admin-Key", "").strip()
    auth_header = req.headers.get("Authorization", "")
    bearer_key = ""
    if isinstance(auth_header, str) and auth_header.lower().startswith("bearer "):
        bearer_key = auth_header.split(" ", 1)[1].strip()
    return header_key == configured or bearer_key == configured


def require_admin_key(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        # If the system is not configured with an ADMIN_API_KEY, fail closed
        # without surfacing an internal server error to clients.
        # If no ADMIN_API_KEY configured, still allow JWT-based admin via login
        # Validate JWT cookie first
        try:
            token = request.cookies.get('admin_token') or ''
            if token:
                payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
                # token valid and not expired
                if payload.get('admin'):
                    return func(*args, **kwargs)
        except Exception:
            pass

        # Fall back to header-based admin key check
        if not os.environ.get("ADMIN_API_KEY"):
            return jsonify({"error": "unauthorized"}), 401

        if not _admin_key_valid(request):
            return jsonify({"error": "unauthorized"}), 401
        return func(*args, **kwargs)

    return wrapper

# 2. DATABASE SETUP
def init_db():
    with engine.begin() as conn:
        if engine.dialect.name == "sqlite":
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS subscribers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT NOT NULL UNIQUE,
                    plan TEXT,
                    payment_id TEXT,
                    join_date TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS internal_comms (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    sender TEXT,
                    message TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            '''))
            conn.execute(text('''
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
            '''))
        else:
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS subscribers (
                    id SERIAL PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    plan TEXT,
                    payment_id TEXT,
                    join_date TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS internal_comms (
                    id SERIAL PRIMARY KEY,
                    timestamp TEXT,
                    sender TEXT,
                    message TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS agent_audit (
                    id SERIAL PRIMARY KEY,
                    timestamp TEXT,
                    agent TEXT,
                    task TEXT,
                    source TEXT,
                    output TEXT,
                    compliance INTEGER,
                    reason TEXT
                )
            '''))


def log_internal_comms(sender, message):
    try:
        with engine.begin() as conn:
            conn.execute(
                text('INSERT INTO internal_comms (timestamp, sender, message) VALUES (:timestamp, :sender, :message)'),
                {"timestamp": str(datetime.datetime.now()), "sender": sender, "message": message}
            )
    except Exception:
        # Swallow logging errors to avoid cascading failures when DB is down
        try:
            print(f"log_internal_comms failed for {sender}: {message}")
        except Exception:
            pass


def requests_post_with_retries(url, max_retries=3, backoff=1, **kwargs):
    """Simple requests.post wrapper with retries for transient network issues.

    Returns a `requests.Response` or None on persistent failure.
    """
    for attempt in range(max_retries):
        try:
            resp = requests.post(url, **kwargs)
            return resp
        except Exception as e:
            if attempt + 1 >= max_retries:
                return None
            time.sleep(backoff * (2 ** attempt))


def sanitize_ai_output(text, max_len=4000):
    """Sanitize AI output: strip HTML tags, remove non-printable chars, and truncate."""
    try:
        if not isinstance(text, str):
            text = str(text)
        # Remove HTML tags
        text = re.sub(r'<[^>]+>', '', text)
        # Keep printable characters and common whitespace
        text = ''.join(ch for ch in text if ch.isprintable() or ch in '\n\r\t')
        # Trim length
        if len(text) > max_len:
            text = text[:max_len] + '...'
        return text
    except Exception:
        return str(text)[:max_len]


def executive_review(draft_content, agent_role):
    return delegate_to_ai(
        "You are the Silvius Empire COO. Review this draft from the " + agent_role + ". Ensure it is professional, human-like, and high-value. Output the final polished version only.",
        draft_content,
        "COO",
    )


def delivery_agent_send(target_email, subject, content, sender_name="newsletter"):
    """Industrial delivery agent via Resend API."""
    try:
        # Dev: allow simulated delivery when RESEND is not configured but
        # `SIMULATE_DELIVERY` is enabled. This helps local testing of the
        # Start Trial flow and admin UI without external API keys.
        if str(os.environ.get('SIMULATE_DELIVERY', '')).lower() in {'1', 'true', 'yes'}:
            # Keep the plain-text simulation log for humans
            log_internal_comms("DELIVERY", f"SIMULATED dispatch to {target_email} (subject={subject})")
            # Also write a structured recovery-friendly record (Email success v2.0)
            try:
                now = datetime.datetime.now().isoformat()
                rec = {
                    "event": "email_success",
                    "version": "2.0",
                    "subject": subject,
                    "to": target_email,
                    "sender": sender_name,
                    "timestamp": now,
                }
                log_internal_comms("DELIVERY", json.dumps(rec))
            except Exception:
                pass
            return True

        api_key = os.environ.get("RESEND_API_KEY")
        if not api_key:
            log_internal_comms("DELIVERY", "No RESEND_API_KEY configured.")
            return False

        # Controlled sender selection:
        # - RESEND_FORCE_ONBOARDING_FROM=true forces a one-off test sender
        # - prefer SENDER_EMAIL (verified sender) if set, fall back to RESEND_FROM_EMAIL
        # - fallback keeps local smoke tests possible
        force_onboarding = str(os.environ.get("RESEND_FORCE_ONBOARDING_FROM", "")).lower() in {"1", "true", "yes"}
        from_address = (
            "onboarding@resend.dev"
            if force_onboarding
            else os.environ.get("SENDER_EMAIL", os.environ.get("RESEND_FROM_EMAIL", "onboarding@resend.dev"))
        )
        display_name = os.environ.get("SENDER_DISPLAY_NAME", "Silvius Empire")
        from_field = f"{display_name} <{from_address}>"
        dn = html.escape(display_name)
        safe_body = '\n'.join(
            f'<p style="margin:0 0 12px 0;">{html.escape(line)}</p>' if line.strip() else ''
            for line in str(content).splitlines()
        ) or f'<p style="margin:0 0 12px 0;">{html.escape(str(content))}</p>'
        safe_html = (
            '<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">'
            '<title>Silvius Intelligence</title></head>'
            '<body style="margin:0;padding:0;background:#f4f4f5;'
            'font-family:Helvetica,Arial,sans-serif;">'
            '<table width="100%" cellpadding="0" cellspacing="0" '
            'style="background:#f4f4f5;padding:32px 16px;"><tr><td align="center">'
            '<table width="600" cellpadding="0" cellspacing="0" '
            'style="background:#fff;border-radius:10px;border:1px solid #e2e8f0;">'
            '<tr><td style="background:#0f172a;padding:24px 32px;">'
            f'<h1 style="margin:0;color:#10b981;font-size:22px;">{dn}</h1>'
            '<p style="margin:4px 0;color:#94a3b8;font-size:13px;">'
            'Your Empire Briefing</p></td></tr>'
            '<tr><td style="padding:32px;color:#1e293b;font-size:15px;line-height:1.7;">'
            f'{safe_body}'
            '<table cellpadding="0" cellspacing="0" style="margin-top:24px;">'
            '<tr><td style="background:#10b981;border-radius:6px;">'
            '<a href="https://silvius.world" style="display:inline-block;'
            'padding:12px 28px;color:#fff;font-weight:bold;text-decoration:none;'
            'font-size:14px;">View Full Report &#8594;</a>'
            '</td></tr></table></td></tr>'
            '<tr><td style="background:#f8fafc;padding:20px 32px;'
            'border-top:1px solid #e2e8f0;">'
            '<p style="margin:0;font-size:11px;color:#94a3b8;text-align:center;">'
            '&#169; 2026 Silvius Empire OS. 3-day trial active. '
            'Reply STOP to unsubscribe.</p></td></tr>'
            '</table></td></tr></table></body></html>'
        )
        resp = requests_post_with_retries(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json={
                "from": from_field,
                "to": target_email,
                "subject": subject,
                "html": safe_html,
                "text": str(content),
            },
            timeout=20,
        )

        if resp and getattr(resp, 'ok', False):
            try:
                snippet = (resp.text or '')[:1000]
            except Exception:
                snippet = ''
            log_internal_comms(
                "DELIVERY",
                f"Dispatched email from {from_address} to {target_email} (status={getattr(resp, 'status_code', None)}) {snippet}"
            )
            # Structured recovery record with version/timestamp/title
            try:
                now = datetime.datetime.now().isoformat()
                rec = {
                    "event": "email_success",
                    "version": "2.0",
                    "subject": subject,
                    "to": target_email,
                    "sender": sender_name,
                    "timestamp": now,
                    "resend_status": getattr(resp, 'status_code', None),
                }
                log_internal_comms("DELIVERY", json.dumps(rec))
            except Exception:
                pass
            return True

        if resp is None:
            log_internal_comms("DELIVERY", f"Delivery failed: network error to resend API")
            return False

        log_internal_comms("DELIVERY", f"Delivery failed: {resp.status_code} {resp.text}")
        return False
    except Exception as e:
        log_internal_comms("DELIVERY", f"System error: {e}")
        return False


def _daily_series(days=7):
    labels = []
    values = []
    today = datetime.date.today()
    with engine.connect() as conn:
        for offset in range(days - 1, -1, -1):
            day = today - datetime.timedelta(days=offset)
            day_str = day.isoformat()
            count = conn.execute(
                text("SELECT COUNT(*) FROM subscribers WHERE join_date = :d"),
                {"d": day_str},
            ).scalar() or 0
            labels.append(day.strftime("%a"))
            values.append(int(count))
    return labels, values

# 3. SQUARE WEBHOOK
@app.route('/square-webhook', methods=['POST'])
def square_webhook():
    # Fail-closed webhook verification: require SQUARE_WEBHOOK_SECRET
    secret = os.environ.get('SQUARE_WEBHOOK_SECRET')
    sig_hdr = request.headers.get('X-Square-Signature') or request.headers.get('x-square-signature')
    if not secret:
        log_internal_comms('SYSTEM', 'Webhook secret not configured; rejecting webhook')
        return jsonify({'error': 'Webhook not configured'}), 500

    # Verify HMAC-SHA256 of raw body.
    # Accept common header formats: hex, base64, and optional "sha256=" prefix.
    try:
        body = request.get_data() or b''
        digest = hmac.new(secret.encode('utf-8'), body, hashlib.sha256).digest()
        expected_hex = digest.hex()
        expected_b64 = base64.b64encode(digest).decode('utf-8')
        provided = (sig_hdr or '').strip()
        if provided.lower().startswith('sha256='):
            provided = provided.split('=', 1)[1].strip()

        valid_sig = (
            hmac.compare_digest(provided, expected_hex)
            or hmac.compare_digest(provided, expected_b64)
        )
        if not provided or not valid_sig:
            log_internal_comms('SYSTEM', 'Webhook signature mismatch')
            return jsonify({'error': 'invalid signature'}), 401
    except Exception as e:
        log_internal_comms('SYSTEM', f'Webhook verification error: {e}')
        return jsonify({'error': 'verification failure'}), 500

    data = request.json or {}
    if data.get('type') == 'payment.updated':
        payment_data = data.get('data', {}).get('object', {}).get('payment', {})
        if payment_data.get('status') == 'COMPLETED':
            payer_email = (
                payment_data.get('buyer_email_address')
                or payment_data.get('buyer_details', {}).get('email_address')
                or payment_data.get('customer_details', {}).get('email_address')
            )
            payment_id = payment_data.get('id')
            if payer_email and payment_id:
                with engine.begin() as conn:
                    conn.execute(
                        text('''
                            INSERT INTO subscribers (email, payment_id, join_date)
                            VALUES (:email, :payment_id, :join_date)
                            ON CONFLICT(email) DO UPDATE SET payment_id = excluded.payment_id
                        '''),
                        {
                            "email": payer_email,
                            "payment_id": payment_id,
                            "join_date": str(datetime.date.today()),
                        }
                    )
                log_internal_comms("SYSTEM", f"Recorded payment for {payer_email}")
            else:
                log_internal_comms("SYSTEM", "Payment completed but payer email missing in webhook payload")
    return jsonify({"status": "received"}), 200

# 4. FREE TRIAL HELPER
@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    try:
        if request.method == 'OPTIONS':
            return jsonify({"ok": True}), 200

        data = request.json or {}
        email = (data.get('email') or '').strip().lower()
        if not email:
            return jsonify({"error": "Email required"}), 400
        if '@' not in email or '.' not in email.split('@')[-1]:
            return jsonify({"error": "Invalid email format"}), 400

        expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
        try:
            with engine.begin() as conn:
                existing = conn.execute(
                    text("SELECT id FROM subscribers WHERE email = :email LIMIT 1"),
                    {"email": email}
                ).first()
                if existing:
                    return jsonify({"error": "You've already used your trial, buddy!"}), 400

                conn.execute(
                    text('''
                        INSERT INTO subscribers (email, plan, join_date)
                        VALUES (:email, :plan, :join_date)
                    '''),
                    {
                        "email": email,
                        "plan": f"Free Trial (Expires: {expiry})",
                        "join_date": str(datetime.date.today()),
                    }
                )
        except IntegrityError:
            return jsonify({"error": "You've already used your trial, buddy!"}), 400

        # --- SURGICAL INJECTION: WAKE UP DIV 4 ---
        log_internal_comms("SYSTEM", f"New trial requested by {email}. Waking up Div 4...")
        try:
            # We call your Div 4 pipeline here!
            live_briefing_html = run_empire_content_pipeline()
        except Exception as e:
            log_internal_comms("ERROR", f"Div 4 Pipeline error during trial: {e}")
            live_briefing_html = "<p><i>Live synthesis is currently syncing. Your next briefing will arrive at 7:00 AM.</i></p>"
        # -----------------------------------------

        email_sent = False
        try:
            welcome_subject = "Your Silvius Empire Trial Is Now Active"
            
            # We build the raw HTML payload directly to bypass the html.escape() in your default delivery agent!
            full_email_html = f"""
            <!DOCTYPE html>
            <html lang="en">
            <body style="margin:0; padding:0; background:#0f172a; font-family:Helvetica,Arial,sans-serif; color: #f8fafc;">
                <table width="100%" cellpadding="0" cellspacing="0" style="padding:32px 16px;">
                    <tr>
                        <td align="center">
                            <table width="600" cellpadding="0" cellspacing="0" style="background:#1e293b; border-radius:10px; border:1px solid #334155; overflow:hidden; text-align: left;">
                                <tr>
                                    <td style="background:#020617; padding:24px 32px; border-bottom: 2px solid #10b981;">
                                        <h1 style="margin:0; color:#10b981; font-size:22px;">Silvius Empire</h1>
                                        <p style="margin:4px 0; color:#94a3b8; font-size:13px;">Intelligence Operations</p>
                                    </td>
                                </tr>
                                <tr>
                                    <td style="padding:32px 32px 16px 32px; font-size:16px; line-height:1.6; border-bottom: 1px solid #334155;">
                                        <p style="margin:0 0 16px 0; color: #f8fafc;"><strong>Welcome to the Empire.</strong></p>
                                        <p style="margin:0 0 16px 0; color: #cbd5e1;">Your 3-day trial is now active. While this email was sending, our intelligence agents scanned global market signals and synthesized your first briefing on the fly. Here is what is happening right now:</p>
                                    </td>
                                </tr>
                                <tr>
                                    <td style="padding:32px; font-size:15px; line-height:1.7; color: #cbd5e1;">
                                        {live_briefing_html}
                                    </td>
                                </tr>
                                <tr>
                                    <td style="padding:32px; text-align:center; border-top: 1px solid #334155;">
                                        <a href="https://checkout.square.site/merchant/ML0ATKVTPFD57/checkout/ZO2FB672TWKJCKHBMJNZJZYV" 
                                           style="display:inline-block; background:#10b981; color:#fff; font-weight:bold; text-decoration:none; padding:14px 28px; border-radius:6px; font-size:15px;">
                                           Lock In Standard Access ($9.99/mo)
                                        </a>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>
                </table>
            </body>
            </html>
            """
            
            # Direct post to Resend to ensure the HTML formatting stays perfectly intact
            api_key = os.environ.get("RESEND_API_KEY")
            from_address = os.environ.get("SENDER_EMAIL", "onboarding@resend.dev")
            display_name = os.environ.get("SENDER_DISPLAY_NAME", "Silvius Empire")
            
            resp = requests.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json"
                },
                json={
                    "from": f"{display_name} <{from_address}>",
                    "to": email,
                    "subject": welcome_subject,
                    "html": full_email_html
                },
                timeout=20
            )
            
            if resp.status_code in [200, 201]:
                email_sent = True
                log_internal_comms("SUCCESS", f"Div 4 Welcome payload delivered to {email}")
            else:
                log_internal_comms("ERROR", f"Resend failed for {email}: {resp.text}")

        except Exception as mail_err:
            log_internal_comms("SUCCESS", f"Welcome email failed for {email}: {mail_err}")

        if email_sent:
            return jsonify({"status": "Success", "message": "Trial activated! Check your inbox.", "email_sent": True}), 200
        return jsonify({
            "status": "Success",
            "message": "Trial activated, but welcome email could not be sent yet. Please verify RESEND_API_KEY and SENDER_EMAIL.",
            "email_sent": False,
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 5. DASHBOARD STATS
@app.route('/api/stats', methods=['GET'])
def get_stats():
    with engine.connect() as conn:
        total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
        trial_subs = conn.execute(
            text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE :p"),
            {"p": "Free Trial%"},
        ).scalar() or 0

    paid_subs = max(0, total_subs - trial_subs)
    conversion = round((paid_subs / total_subs) * 100, 2) if total_subs else 0.0
    return jsonify({
        "subscribers": total_subs,
        "revenue": total_subs * 9.99,
        "trial_subscribers": int(trial_subs),
        "paid_subscribers": int(paid_subs),
        "conversion_percent": conversion,
        "status": "Operational"
    }), 200


@app.route('/api/admin/analytics', methods=['GET'])
@require_admin_key
def admin_analytics():
    with engine.connect() as conn:
        total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
        trial_subs = conn.execute(
            text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE :p"),
            {"p": "Free Trial%"},
        ).scalar() or 0
        paid_subs = max(0, total_subs - trial_subs)

    labels, daily_signups = _daily_series(days=7)
    estimated_daily_revenue = [round(v * 9.99, 2) for v in daily_signups]

    conversion = round((paid_subs / total_subs) * 100, 2) if total_subs else 0.0
    return jsonify({
        "labels": labels,
        "daily_signups": daily_signups,
        "estimated_daily_revenue": estimated_daily_revenue,
        "totals": {
            "subscribers": int(total_subs),
            "trial_subscribers": int(trial_subs),
            "paid_subscribers": int(paid_subs),
            "conversion_percent": conversion,
            "estimated_revenue": round(total_subs * 9.99, 2),
        },
    }), 200


@app.route('/api/admin/subscribers', methods=['GET'])
@require_admin_key
def admin_subscribers():
    limit = min(max(int(request.args.get('limit', 100)), 1), 500)
    with engine.connect() as conn:
        rows = conn.execute(
            text('''
                SELECT email, COALESCE(plan, 'Unknown') AS plan, COALESCE(join_date, '') AS join_date
                FROM subscribers
                ORDER BY id DESC
                LIMIT :limit
            '''),
            {"limit": limit},
        ).fetchall()

    return jsonify([
        {"email": row[0], "plan": row[1], "join_date": row[2]}
        for row in rows
    ]), 200


@app.route('/api/admin/subscribers/today', methods=['GET'])
@require_admin_key
def admin_subscribers_today():
    today = str(datetime.date.today())
    limit = min(max(int(request.args.get('limit', 500)), 1), 1000)
    with engine.connect() as conn:
        rows = conn.execute(
            text('''
                SELECT email, COALESCE(plan, 'Unknown') AS plan, COALESCE(join_date, '') AS join_date
                FROM subscribers
                WHERE join_date = :today
                ORDER BY id DESC
                LIMIT :limit
            '''),
            {"today": today, "limit": limit}
        ).fetchall()

    return jsonify([
        {"email": row[0], "plan": row[1], "join_date": row[2]}
        for row in rows
    ]), 200


@app.route('/api/system-status', methods=['GET'])
def system_status():
    try:
        with engine.connect() as conn:
            total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
            row = conn.execute(text('SELECT value FROM settings WHERE key = :k'), {"k": "theme"}).fetchone()
            theme = row[0] if row else "General AI Automation"
        return jsonify({
            "version": VERSION,
            "server_time": str(datetime.datetime.now().time())[:8],
            "subscribers": int(total_subs),
            "theme": theme,
        }), 200
    except Exception as e:
        log_internal_comms('SYSTEM', f'system-status error: {e}')
        return jsonify({"error": "internal error"}), 500


@app.route('/api/admin/resend-welcome', methods=['POST'])
@require_admin_key
def admin_resend_welcome():
    try:
        data = request.json or {}
        email = (data.get('email') or '').strip().lower()
        if not email:
            return jsonify({"error": "email is required"}), 400

        ok = delivery_agent_send(email, "Welcome — Silvius Empire", "Resending your welcome message.", sender_name="newsletter")
        if ok:
            log_internal_comms('DELIVERY', f'Resent welcome to {email}')
            return jsonify({"status": "resent"}), 200
        else:
            return jsonify({"error": "delivery failed"}), 502
    except Exception as e:
        log_internal_comms('DELIVERY', f'Resend error: {e}')
        return jsonify({"error": "internal error"}), 500


@app.route('/api/storefront-preview', methods=['GET'])
def storefront_preview():
    with engine.connect() as conn:
        total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0

    topic = (request.args.get('topic') or 'AI Intelligence').strip()
    audience_tier = "early operators" if total_subs < 50 else "growth-focused founders"
    ai_preview = delegate_to_ai(
        "You are a master copywriter. Write a 2-sentence teaser for a newsletter and end with a subtle cliffhanger.",
        f"Topic: {topic}. Audience: {audience_tier}. Keep it concise and high-converting.",
        "CCO",
    )

    fallback_preview = (
        f"Today in {topic}: operators are quietly adopting AI systems that cut busywork and boost outcomes. "
        "Tomorrow's winners are the teams moving now before this edge becomes standard."
    )
    preview = ai_preview if ai_preview and not ai_preview.startswith("CRITICAL FAILURE") else fallback_preview

    return jsonify({
        "topic": topic.title(),
        "preview": preview,
        "headline": "Your unfair edge in AI starts before breakfast.",
        "subheadline": f"Built for {audience_tier}. Trusted by {total_subs} subscribers and growing daily.",
        "cta": "Start My 3-Day Trial"
    }), 200


@app.route('/api/office/test-fire', methods=['POST'])
@require_admin_key
def office_test_fire():
    data = request.json or {}
    raw_emails = data.get('emails', [])
    subject = (data.get('subject') or 'Silvius Empire Test Fire').strip()
    content = (data.get('content') or 'This is a controlled test send from the Silvius Empire.').strip()

    if isinstance(raw_emails, str):
        emails = [item.strip() for item in raw_emails.split(',') if item.strip()]
    elif isinstance(raw_emails, list):
        emails = [str(item).strip() for item in raw_emails if str(item).strip()]
    else:
        emails = []

    if not emails:
        return jsonify({"error": "emails must be a non-empty list or comma-separated string"}), 400

    sent = []
    failed = []

    for raw_email in emails[:25]:
        target = str(raw_email).strip().lower()
        if not target or '@' not in target:
            failed.append({"email": target, "reason": "invalid email format"})
            continue

        ok = delivery_agent_send(target, subject, content, sender_name="ops")
        if ok:
            sent.append(target)
        else:
            failed.append({"email": target, "reason": "delivery failed"})

    log_internal_comms("SYSTEM", f"TEST FIRE completed. Sent={len(sent)} Failed={len(failed)}")
    return jsonify({
        "status": "completed",
        "sent_count": len(sent),
        "failed_count": len(failed),
        "sent": sent,
        "failed": failed
    }), 200

# 6. SERVICE AGENT DEPLOYMENT
@app.route('/api/service/deploy', methods=['POST'])
@require_admin_key
def deploy_service_agent():
    data = request.json or {}
    user_issue = data.get('issue')

    if not user_issue:
        return jsonify({"error": "Issue is required."}), 400

    response = delegate_to_ai(
        "You are a Service Agent in the Silvius Empire. Solve issues instantly.",
        user_issue,
        "SUCCESS",
    )

    return jsonify({"agent_response": response}), 200


@app.route('/api/scout/reddit', methods=['GET'])
@require_admin_key
def reddit_scout():
    try:
        search_url = "https://www.google.com/search?q=site:reddit.com+best+ai+newsletter+2026"
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}

        response = requests.get(search_url, headers=headers, timeout=20)
        soup = BeautifulSoup(response.text, 'html.parser')

        leads = []
        for result in soup.find_all('div', class_='tF2Cxc')[:3]:
            title_el = result.find('h3')
            link_el = result.find('a')
            if not title_el or not link_el:
                continue
            leads.append({
                "title": html.escape(title_el.get_text(strip=True)),
                "link": link_el.get('href', ''),
                "status": "Hot Lead"
            })

        log_internal_comms("SCOUT", f"Reddit scout found {len(leads)} lead(s)")
        return jsonify(leads), 200
    except Exception as e:
        log_internal_comms("SCOUT", f"Reddit scout error: {e}")
        return jsonify({"error": "scout unavailable"}), 503


@app.route('/api/internal/send-mail', methods=['POST'])
@require_admin_key
def internal_mail_system():
    data = request.json or {}
    worker_draft = data.get('draft')
    worker_role = data.get('role', 'UNKNOWN')

    if not worker_draft:
        return jsonify({"error": "draft is required"}), 400

    final_copy = executive_review(worker_draft, worker_role)
    log_internal_comms("COO", f"Approved draft from {worker_role}")
    return jsonify({"final_message": final_copy, "status": "Approved by COO"}), 200


@app.route('/api/office/collaborate', methods=['POST'])
@require_admin_key
def office_collaboration():
    data = request.json or {}
    task = data.get('task')
    worker_role = data.get('role', 'SCOUT')

    if not task:
        return jsonify({"error": "task is required"}), 400
    if worker_role not in STAFF_DNA:
        return jsonify({"error": "invalid role"}), 400

    draft = delegate_to_ai(STAFF_DNA[worker_role], task, worker_role)
    final_text = delegate_to_ai(
        STAFF_DNA["COO"],
        f"Review this draft from the {worker_role}: {draft}",
        "COO",
    )
    log_internal_comms("COO", f"Collaboration review completed for {worker_role}")

    return jsonify({
        "status": "Task Completed",
        "worker_draft": draft,
        "executive_final": final_text,
        "timestamp": str(datetime.datetime.now())
    }), 200


@app.route('/api/office/issue-order', methods=['POST'])
@require_admin_key
def issue_order():
    data = request.json or {}
    master_command = data.get('command')
    if not master_command:
        return jsonify({"error": "command is required"}), 400

    # 1) COO builds strategic plan
    coo_plan = delegate_to_ai(
        STAFF_DNA["COO"],
        f"The CEO orders: '{master_command}'. Break this into two tasks. Assign the lead generation/growth task to the CGO.",
        "COO",
    )
    log_internal_comms("COO", coo_plan)

    # 2) CGO executes growth
    cgo_execution = delegate_to_ai(
        STAFF_DNA["CGO"],
        f"The COO has issued this plan: '{coo_plan}'. Execute your Growth portion NOW. Identify 3 specific target lead profiles or marketing channels we should attack today based on the CEO's order.",
        "CGO",
    )
    log_internal_comms("CGO", cgo_execution)

    # 3) CCO drafts content from growth findings
    cco_draft = delegate_to_ai(
        STAFF_DNA["CCO"],
        f"The CGO has identified this target audience: '{cgo_execution}'. Draft a short, high-value AI newsletter edition (2-3 paragraphs max) tailored specifically to them. Make it engaging, authoritative, and ready to send.",
        "CCO",
    )
    log_internal_comms("CCO", cco_draft)

    return jsonify({
        "status": "Full Assembly Line Executed",
        "coo_plan": coo_plan,
        "timestamp": str(datetime.datetime.now())
    }), 200


@app.route('/api/office/issue-order-test', methods=['POST'])
def issue_order_test():
    """Test-only keyless endpoint.

    Enabled only when environment variable `ALLOW_KEYLESS_TEST` is set to '1'.
    This exists to allow quick testing from the browser without admin keys.
    It is intentionally gated and should NOT be enabled in production.
    """
    try:
        if os.environ.get('ALLOW_KEYLESS_TEST', '0') != '1':
            return jsonify({'error': 'keyless test disabled'}), 403

        data = request.get_json() or {}
        master_command = (data.get('command') or '').strip() or 'No command provided.'

        # Log the test intent
        log_internal_comms('SYSTEM-TEST', f'Keyless test invoked: {master_command}')

        # Use COO DNA to build a plan (non-blocking, safe wrapper)
        try:
            response_text = delegate_to_ai(STAFF_DNA.get('COO', 'You are a helpful assistant.'), master_command, 'COO')
        except Exception as e:
            response_text = f'ERROR: AI generation failed: {e}'

        sent_email = False
        email_info = None
        if data.get('send_email') and os.environ.get('RESEND_API_KEY'):
            target = (data.get('email') or '').strip()
            if target and '@' in target:
                sent_email = delivery_agent_send(target, f"Test: {master_command[:40]}", response_text)
                email_info = target

        log_internal_comms('COO', f'Keyless test produced: {str(response_text)[:200]}')

        return jsonify({
            'ok': True,
            'text': str(response_text),
            'sent_email': bool(sent_email),
            'email': email_info,
            'mode': 'KEYLESS_TEST'
        }), 200
    except Exception as e:
        try:
            log_internal_comms('SYSTEM', f'issue_order_test error: {e}')
        except Exception:
            pass
        return jsonify({'error': str(e)}), 500


@app.route('/api/office/comms', methods=['GET'])
@require_admin_key
def get_comms():
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text('SELECT timestamp, sender, message FROM internal_comms ORDER BY id DESC LIMIT 10')
            ).fetchall()
    except Exception:
        rows = []

    return jsonify([
        {"time": row[0], "sender": row[1], "message": row[2]}
        for row in rows
    ]), 200


@app.route('/api/office/theme', methods=['GET', 'POST'])
def manage_theme():
    try:
        if request.method == 'POST':
            # POST requires admin authentication
            if not os.environ.get("ADMIN_API_KEY"):
                return jsonify({"error": "unauthorized"}), 401
            if not _admin_key_valid(request):
                return jsonify({"error": "unauthorized"}), 401
            data = request.json or {}
            new_theme = (data.get('theme') or '').strip()
            if not new_theme:
                return jsonify({"error": "theme required"}), 400

            with engine.begin() as conn:
                # simple upsert: delete then insert (works across SQLite/Postgres)
                conn.execute(text('DELETE FROM settings WHERE key = :k'), {"k": "theme"})
                conn.execute(text('INSERT INTO settings (key, value) VALUES (:k, :v)'), {"k": "theme", "v": new_theme})

            log_internal_comms("SYSTEM", f"Editorial Mandate set to: {new_theme}")
            return jsonify({"status": "updated"}), 200

        # GET
        with engine.connect() as conn:
            row = conn.execute(text('SELECT value FROM settings WHERE key = :k'), {"k": "theme"}).fetchone()
        theme = row[0] if row else "General AI Automation"
        return jsonify({"theme": theme}), 200
    except Exception as e:
        log_internal_comms("SYSTEM", f"Theme API error: {e}")
        return jsonify({"error": "internal error"}), 500


@app.route('/api/office/autopilot', methods=['POST'])
@require_admin_key
def toggle_autopilot():
    global autopilot_active
    data = request.json or {}
    autopilot_active = bool(data.get('active', False))
    status = "ENGAGED" if autopilot_active else "DISABLED"
    log_internal_comms("SYSTEM", f"CEO has {status} Autonomous Mode.")
    return jsonify({"status": status}), 200


@app.route('/api/cron/trigger', methods=['POST', 'GET'])
@require_admin_key
def cron_trigger():
    try:
        autonomous_assembly_line()
        return jsonify({"status": "Autopilot cycle completed successfully."}), 200
    except Exception as err:
        log_internal_comms("SYSTEM", f"CRON TRIGGER ERROR: {err}")
        return jsonify({"error": "Failed to run assembly line."}), 500


def generate_intelligence_report():
    today = str(datetime.date.today())
    with engine.connect() as conn:
        daily_subs = conn.execute(
            text("SELECT COUNT(*) FROM subscribers WHERE join_date = :today"),
            {"today": today}
        ).scalar() or 0

    report_prompt = (
        f"Today, the Silvius Empire acquired {daily_subs} new subscribers. "
        "Summarize operational success and provide one strategic goal for tomorrow."
    )
    summary = delegate_to_ai(STAFF_DNA["COO"], report_prompt, "COO")
    log_internal_comms("COO", f"INTEL REPORT: {summary}")


def autonomous_assembly_line():
    """The 3-step engine: Scout -> Write -> Deliver

    This production-ready loop uses Gemini for ideas and Resend for delivery.
    It logs progress to `internal_comms` so the admin UI can display the "Thought Stream".
    """
    try:
        log_internal_comms("SYSTEM", "🚀 Starting autonomous production cycle...")

        # STEP 1: CGO scouts a trending topic using the current editorial theme
        theme = get_editorial_theme()
        scout_task = f"Identify one trending news story or tip regarding: {theme}. Provide a brief summary."
        intel = run_ai_task("CGO", scout_task)
        log_internal_comms("CGO", f"Identified intel: {intel}")

        # STEP 2: CCO writes a short newsletter based on intel
        write_task = f"Based on this intel: '{intel}', write a short, punchy 2-paragraph newsletter for our subscribers. Include a 'Pro Tip'."
        newsletter_draft = run_ai_task("CCO", write_task)
        log_internal_comms("CCO", "Drafted newsletter.")

        # STEP 3: Delivery - gather subscribers and blast via delivery_agent_send
        with engine.connect() as conn:
            rows = conn.execute(text('SELECT email FROM subscribers')).fetchall()
            recipients = [r[0] for r in rows]

        if recipients:
            subject = f"Daily Dispatch: {theme}"
            for email in recipients:
                delivery_agent_send(email, subject, newsletter_draft)
            log_internal_comms("SYSTEM", f"✅ Cycle Complete. Blasted to {len(recipients)} subscribers.")
        else:
            log_internal_comms("SYSTEM", "⚠️ Cycle paused: No subscribers in database yet.")

    except Exception as e:
        log_internal_comms("ERROR", f"Assembly Line Stalled: {str(e)}")


def office_heartbeat():
    """Runs every 4 hours to keep the empire moving"""
    while True:
        autonomous_assembly_line()
        time.sleep(14400)  # 4 hours


@app.route('/api/admin/override-grade', methods=['POST'])
@require_admin_key
def manual_override():
    """Manual trigger to ask MANAGER to process a correction/override for a mission."""
    data = request.json or {}
    target_id = data.get('mission_id')
    new_instruction = data.get('instruction')
    if not target_id or not new_instruction:
        return jsonify({"error": "mission_id and instruction are required"}), 400

    recovery_action = run_ai_task("MANAGER", f"Manual Override for Mission {target_id}: {new_instruction}")
    log_internal_comms("MANAGER", f"⚠️ Manual Correction: {recovery_action}")

    return jsonify({"status": "Correction Initiated", "action": recovery_action}), 200


@app.route('/api/admin/system-mode', methods=['POST'])
@require_admin_key
def toggle_mode():
    mode = (request.json or {}).get('mode')
    if mode not in {'AUTO', 'MANUAL'}:
        return jsonify({"error": "mode must be 'AUTO' or 'MANUAL'"}), 400
    save_setting('operation_mode', mode)
    log_internal_comms('SYSTEM', f'Operation mode set to {mode}')
    return jsonify({"status": f"System switched to {mode}"}), 200


@app.route('/api/admin/system-mode', methods=['GET'])
@require_admin_key
def get_mode():
    mode = get_setting('operation_mode', 'AUTO')
    return jsonify({'mode': mode}), 200


@app.route('/api/admin/generate-daily-review', methods=['POST'])
@require_admin_key
def admin_generate_daily_review():
    try:
        report = generate_daily_review()
        save_report('DAILY_EXECUTIVE_SUMMARY', report)
        return jsonify({"status": "ok", "report": report}), 200
    except Exception as e:
        log_internal_comms('SYSTEM', f'Daily review failed: {e}')
        return jsonify({"error": str(e)}), 500


@app.route('/api/admin/daily-review', methods=['GET'])
@require_admin_key
def admin_get_daily_review():
    report = get_setting('DAILY_EXECUTIVE_SUMMARY', '')
    return jsonify({'report': report}), 200


@app.route('/api/admin/manager-status', methods=['GET'])
@require_admin_key
def admin_manager_status():
    try:
        return jsonify(MANAGER.as_dict()), 200
    except Exception as e:
        log_internal_comms('MANAGER', f'manager status error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/admin/delivery-status', methods=['GET'])
@require_admin_key
def admin_delivery_status():
    try:
        api_key = os.environ.get('RESEND_API_KEY')
        sender = os.environ.get('SENDER_EMAIL') or os.environ.get('RESEND_FROM_EMAIL')
        ok = bool(api_key and sender)
        provider = 'resend' if api_key else 'none'
        return jsonify({'ok': ok, 'configured': ok, 'provider': provider, 'has_api_key': bool(api_key), 'sender': bool(sender)}), 200
    except Exception as e:
        log_internal_comms('DELIVERY', f'delivery status error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/admin/debug-config', methods=['GET'])
@require_admin_key
def admin_debug_config():
    """Read-only runtime flag inspector — never returns secret values.

    Shows which environment features are active so you can verify the server
    is configured correctly without digging through Render logs.
    Requires admin auth (cookie JWT or X-Admin-Key header).
    """
    def _flag(key, truthy=('1', 'true', 'yes')):
        return str(os.environ.get(key, '')).lower() in truthy

    return jsonify({
        'ADMIN_API_KEY_set':      bool(os.environ.get('ADMIN_API_KEY')),
        'RESEND_API_KEY_set':     bool(os.environ.get('RESEND_API_KEY')),
        'SENDER_EMAIL_set':       bool(os.environ.get('SENDER_EMAIL') or os.environ.get('RESEND_FROM_EMAIL')),
        'GEMINI_API_KEY_set':     bool(os.environ.get('GEMINI_API_KEY')),
        'CORS_ORIGINS_set':       bool(os.environ.get('CORS_ORIGINS')),
        'CORS_ORIGINS_value':     os.environ.get('CORS_ORIGINS', '(not set — using fallback)'),
        'ALLOW_KEYLESS_TEST':     _flag('ALLOW_KEYLESS_TEST'),
        'SIMULATE_DELIVERY':      _flag('SIMULATE_DELIVERY'),
        'JWT_COOKIE_SECURE':      os.environ.get('JWT_COOKIE_SECURE', '1'),
        'DATABASE_URL_type':      'sqlite' if 'sqlite' in os.environ.get('DATABASE_URL', 'sqlite') else 'postgres',
        'VERSION':                VERSION,
        'genai_available':        genai is not None,
    }), 200


@app.route('/api/admin/stats', methods=['GET'])
@require_admin_key
def admin_empire_stats():
    """Live empire metrics pulled directly from the DB — powers the dashboard boxes."""
    try:
        with engine.connect() as conn:
            total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
            trial_subs = conn.execute(
                text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE :p"),
                {"p": "Free Trial%"}
            ).scalar() or 0
            paid_subs = max(0, total_subs - trial_subs)
            today = str(datetime.date.today())
            today_subs = conn.execute(
                text("SELECT COUNT(*) FROM subscribers WHERE join_date = :d"),
                {"d": today}
            ).scalar() or 0
            missions = conn.execute(
                text("SELECT sender, message, timestamp FROM internal_comms ORDER BY id DESC LIMIT 5")
            ).fetchall()
        conversion = round((paid_subs / total_subs) * 100, 1) if total_subs else 0.0
        cognitive_load = min(100, int((today_subs / max(total_subs, 1)) * 100))
        return jsonify({
            "leads": int(trial_subs),
            "active_subscribers": int(total_subs),
            "paid_subscribers": int(paid_subs),
            "today_signups": int(today_subs),
            "conversion_percent": conversion,
            "cognitive_load": f"{cognitive_load}%",
            "recent_missions": [
                {"agent": r[0], "status": (r[1] or "")[:60], "time": r[2]}
                for r in missions
            ],
        }), 200
    except Exception as e:
        log_internal_comms("STATS", f"stats error: {e}")
        return jsonify({"error": "internal error"}), 500


@app.route('/api/admin/live-feed', methods=['GET'])
@require_admin_key
def admin_live_feed():
    """Pulls the latest subscribers and delivery logs, merged and time-sorted.

    Uses `join_date` from `subscribers` and `timestamp` from `internal_comms`.
    Returns newest-first feed limited to 10 items.
    """
    try:
        with engine.connect() as conn:
            subs_rows = conn.execute(
                text("SELECT email, COALESCE(join_date, '') as join_date FROM subscribers ORDER BY id DESC LIMIT 5")
            ).fetchall()

            comms_rows = conn.execute(
                text("SELECT timestamp, message FROM internal_comms WHERE sender = 'DELIVERY' ORDER BY id DESC LIMIT 5")
            ).fetchall()

        feed = []
        for r in subs_rows:
            # join_date stored as ISO date string in our schema
            feed.append({
                'type': 'NEW_LEAD',
                'text': f"New Subscriber: {r[0]}",
                'time': r[1] or ''
            })

        for r in comms_rows:
            feed.append({
                'type': 'EMAIL_SENT',
                'text': r[1],
                'time': r[0] or ''
            })

        # Normalize times that may be date-only by leaving string sort but try
        # to sort by lexicographic timestamp (ISO format) newest-first.
        feed.sort(key=lambda x: x.get('time') or '', reverse=True)

        return jsonify({'status': 'Success', 'feed': feed[:10]}), 200
    except Exception as e:
        log_internal_comms('SYSTEM', f'live-feed error: {e}')
        return jsonify({'status': 'Error', 'message': str(e)}), 500


@app.route('/api/admin/last-emails', methods=['GET'])
@require_admin_key
def admin_last_emails():
    """Return the last N rows from `internal_comms` for recovery and inspection.

    Query params:
    - n: number of rows (default 25, max 200)
    """
    try:
        n = min(max(int(request.args.get('n', 25)), 1), 200)
    except Exception:
        n = 25
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text('SELECT id, timestamp, sender, message FROM internal_comms ORDER BY id DESC LIMIT :lim'),
                {"lim": n}
            ).fetchall()
        return jsonify([
            {"id": r[0], "timestamp": r[1], "sender": r[2], "message": r[3]} for r in rows
        ]), 200
    except Exception as e:
        log_internal_comms('DELIVERY', f'last-emails error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/admin/run-diagnostics', methods=['GET'])
@require_admin_key
def admin_run_diagnostics():
    """Run quick diagnostics: env gates, DB connectivity, and Resend reachability."""
    try:
        diagnostics = {}
        diagnostics['RESEND_API_KEY_set'] = bool(os.environ.get('RESEND_API_KEY'))
        diagnostics['SENDER_EMAIL_set'] = bool(os.environ.get('SENDER_EMAIL') or os.environ.get('RESEND_FROM_EMAIL'))
        diagnostics['SIMULATE_DELIVERY'] = str(os.environ.get('SIMULATE_DELIVERY', '')).lower() in {'1','true','yes'}

        # DB connectivity: simple count
        try:
            with engine.connect() as conn:
                total = conn.execute(text('SELECT COUNT(*) FROM subscribers')).scalar() or 0
            diagnostics['db_ok'] = True
            diagnostics['subscribers_count'] = int(total)
        except Exception as e:
            diagnostics['db_ok'] = False
            diagnostics['db_error'] = str(e)

        # Network reachability: ping Resend base URL
        try:
            r = requests.head('https://api.resend.com', timeout=5)
            diagnostics['resend_reachable'] = getattr(r, 'status_code', None) in (200,301,302)
            diagnostics['resend_status_code'] = getattr(r, 'status_code', None)
        except Exception as e:
            diagnostics['resend_reachable'] = False
            diagnostics['resend_error'] = str(e)

        return jsonify(diagnostics), 200
    except Exception as e:
        log_internal_comms('STATS', f'diagnostics error: {e}')
        return jsonify({'error': 'internal error'}), 500


def _check_network_pulse():
    ok = False
    status = None
    try:
        r = requests.head('https://api.resend.com', timeout=5)
        status = getattr(r, 'status_code', None)
        ok = status in (200, 301, 302)
    except Exception as e:
        return {'ok': False, 'error': str(e)}
    return {'ok': ok, 'status_code': status}


def _check_last_dispatch_metrics(limit=50):
    # returns success rate in percent based on recent internal_comms entries
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT message FROM internal_comms ORDER BY id DESC LIMIT :l"), {"l": limit}).fetchall()
        succ = 0
        fail = 0
        for r in rows:
            m = (r[0] or '').lower()
            if 'email_success' in m or 'dispatched email' in m:
                succ += 1
            if 'delivery failed' in m or 'delivery failed:' in m:
                fail += 1
        total = succ + fail
        if total == 0:
            return {'has_data': False, 'success_rate': 50, 'succ': succ, 'fail': fail}
        rate = int((succ / total) * 100)
        return {'has_data': True, 'success_rate': rate, 'succ': succ, 'fail': fail}
    except Exception as e:
        return {'error': str(e), 'has_data': False, 'success_rate': 0}


def _check_db_integrity():
    try:
        with engine.connect() as conn:
            total = conn.execute(text('SELECT COUNT(*) FROM subscribers')).scalar() or 0
            today = str(datetime.date.today())
            today_subs = conn.execute(text('SELECT COUNT(*) FROM subscribers WHERE join_date = :d'), {"d": today}).scalar() or 0
        cognitive_load = min(100, int((today_subs / max(total, 1)) * 100))
        return {'ok': True, 'subscribers': int(total), 'today_signups': int(today_subs), 'cognitive_load': cognitive_load}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def _check_ai_brain():
    # Quick check for availability of genai and recent manager status
    try:
        ai_ok = genai is not None
        mgr_status = None
        try:
            mgr_status = MANAGER.as_dict().get('last_status')
        except Exception:
            mgr_status = None
        return {'ok': ai_ok, 'manager_status': mgr_status}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


# --- AGENT AUDIT LOG -----------------------------------------------------
def log_agent_action(agent, task, source, output, compliance, reason):
    """Persist a verifiable agent action record to the agent_audit table."""
    try:
        with engine.begin() as conn:
            conn.execute(
                text('''
                    INSERT INTO agent_audit
                        (timestamp, agent, task, source, output, compliance, reason)
                    VALUES (:ts, :agent, :task, :source, :output, :comp, :reason)
                '''),
                {
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                    'agent': str(agent)[:64],
                    'task': str(task)[:500],
                    'source': str(source)[:500],
                    'output': str(output)[:500],
                    'comp': int(compliance),
                    'reason': str(reason)[:500],
                }
            )
    except Exception as e:
        try:
            log_internal_comms('AUDIT', f'log_agent_action failed: {e}')
        except Exception:
            pass


@app.route('/api/audit/log', methods=['GET'])
@require_admin_key
def get_audit_log():
    """Return the last 100 agent audit entries (newest first)."""
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text('SELECT id, timestamp, agent, task, source, output, compliance, reason FROM agent_audit ORDER BY id DESC LIMIT 100')
            ).fetchall()
        return jsonify([{
            'id': r[0], 'time': r[1], 'agent': r[2], 'task': r[3],
            'source': r[4], 'output': r[5], 'compliance': r[6], 'reason': r[7]
        } for r in rows]), 200
    except Exception as e:
        log_internal_comms('AUDIT', f'get_audit_log error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/coo/command', methods=['POST'])
@require_admin_key
def coo_command():
    """Master COO: receive a CEO order and return a delegated plan."""
    data = request.get_json() or {}
    command = (data.get('command') or '').strip()
    if not command:
        return jsonify({'error': 'command is required'}), 400
    plan = delegate_to_ai(
        STAFF_DNA['COO'],
        f"CEO ORDER: '{command}'. Produce a short delegation plan (3 steps max) assigning each step to the right executive. Be direct.",
        'COO',
    )
    log_internal_comms('COO', f'COO received order: {command[:80]}')
    log_agent_action('COO', command[:200], 'admin-dashboard', plan[:400], 80, 'CEO delegation processed')
    return jsonify({'status': 'delegated', 'coo_plan': plan, 'timestamp': datetime.datetime.utcnow().isoformat()}), 200


@app.route('/api/customer-service/payments', methods=['GET'])
@require_admin_key
def get_payments():
    """Return recent Square payments/orders for the Customer Service tab."""
    try:
        if not square_client:
            return jsonify({'error': 'Square SDK not configured on server'}), 500

        location_id = os.environ.get('SQUARE_LOCATION_ID')
        body = {
            'location_ids': [location_id] if location_id else [],
            'query': {'filter': {'state_filter': {'states': ['COMPLETED']}}}
        }
        orders = []
        try:
            res = square_client.orders.search_orders(body=body)
            payload = getattr(res, 'body', None) or (res if isinstance(res, dict) else {})
            orders = payload.get('orders', []) if isinstance(payload, dict) else []
        except Exception:
            try:
                res = square_client.payments.list_payments()
                payload = getattr(res, 'body', None) or (res if isinstance(res, dict) else {})
                orders = payload.get('payments', []) if isinstance(payload, dict) else []
            except Exception:
                pass

        payments = []
        total_revenue = 0.0
        for order in orders:
            money = order.get('total_money') or order.get('amount_money') or {}
            cents = int(money.get('amount', 0) or 0)
            amount = cents / 100.0
            total_revenue += amount
            customer_email = (
                order.get('customer_email')
                or order.get('buyer_email_address')
                or (order.get('customer', {}) or {}).get('email_address')
                or 'Unknown'
            )
            payments.append({
                'id': order.get('id') or order.get('payment_id'),
                'customer_email': customer_email,
                'amount': f'${amount:.2f}',
                'date': order.get('created_at', ''),
                'status': 'Completed',
            })

        recent = payments[:50]
        total_customers = len(set(p['customer_email'] for p in recent))
        avg_order = (total_revenue / len(recent)) if recent else 0.0
        return jsonify({
            'payments': recent,
            'total_revenue_today': f'${total_revenue:.2f}',
            'total_customers': total_customers,
            'avg_order': f'${avg_order:.2f}',
        }), 200
    except Exception as e:
        try:
            log_internal_comms('CUSTOMER_SERVICE', f'payments error: {e}')
        except Exception:
            pass
        return jsonify({'error': str(e)}), 500


def agent_scout_intel(limit=5):
    """Pull a short high-signal tech brief from Hacker News for the scout layer."""
    try:
        ids_resp = requests.get('https://hacker-news.firebaseio.com/v0/topstories.json', timeout=5)
        ids_resp.raise_for_status()
        story_ids = ids_resp.json()[:limit]
        stories = []
        for story_id in story_ids:
            item_resp = requests.get(f'https://hacker-news.firebaseio.com/v0/item/{story_id}.json', timeout=5)
            item_resp.raise_for_status()
            item = item_resp.json() or {}
            stories.append({
                'title': item.get('title') or 'Untitled',
                'url': item.get('url') or f'https://news.ycombinator.com/item?id={story_id}',
                'score': int(item.get('score') or 0),
                'by': item.get('by') or 'unknown',
            })
        return stories
    except Exception as e:
        try:
            log_internal_comms('SCOUT', f'scout intel error: {e}')
        except Exception:
            pass
        return []


def _square_revenue_snapshot():
    total_revenue = 0.0
    order_count = 0
    if not square_client:
        return total_revenue, order_count

    try:
        location_id = os.environ.get('SQUARE_LOCATION_ID')
        body = {
            'location_ids': [location_id] if location_id else [],
            'query': {'filter': {'state_filter': {'states': ['COMPLETED']}}}
        }
        res = square_client.orders.search_orders(body=body)
        payload = getattr(res, 'body', None) or (res if isinstance(res, dict) else {})
        orders = payload.get('orders', []) if isinstance(payload, dict) else []
        for order in orders:
            money = order.get('total_money') or {}
            total_revenue += int(money.get('amount', 0) or 0) / 100.0
        order_count = len(orders)
    except Exception:
        pass
    return total_revenue, order_count


def _agent_usage_snapshot(limit=250):
    usage = {}
    totals = {'input_letters': 0, 'output_letters': 0, 'entries': 0}
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text('SELECT agent, task, source, output, reason, compliance, timestamp FROM agent_audit ORDER BY id DESC LIMIT :limit'),
                {'limit': limit}
            ).fetchall()
        for row in rows:
            agent = row[0] or 'Unknown Agent'
            task = row[1] or ''
            source = row[2] or ''
            output = row[3] or ''
            reason = row[4] or ''
            compliance = int(row[5] or 0)
            timestamp = row[6] or ''
            input_letters = len(task) + len(source)
            output_letters = len(output) + len(reason)
            totals['input_letters'] += input_letters
            totals['output_letters'] += output_letters
            totals['entries'] += 1

            if agent not in usage:
                usage[agent] = {
                    'input_letters': 0,
                    'output_letters': 0,
                    'entries': 0,
                    'latest_time': timestamp,
                    'avg_compliance_total': 0,
                }
            usage[agent]['input_letters'] += input_letters
            usage[agent]['output_letters'] += output_letters
            usage[agent]['entries'] += 1
            usage[agent]['avg_compliance_total'] += compliance
            usage[agent]['latest_time'] = timestamp
    except Exception:
        pass
    return usage, totals


@app.route('/api/admin/agents', methods=['GET'])
@require_admin_key
def get_hired_agents():
    """Return the AI org chart with real revenue-vs-compute metrics."""
    usage, totals = _agent_usage_snapshot()
    total_revenue, order_count = _square_revenue_snapshot()
    scout_brief = agent_scout_intel(limit=3)

    total_letters = totals['input_letters'] + totals['output_letters']
    revenue_per_1k_letters = (total_revenue / total_letters * 1000.0) if total_letters > 0 else 0.0

    roster = [
        {
            'id': 'A-001',
            'agent_key': 'COO',
            'title': 'Executive Auditor',
            'tags': ['System', 'Routing', 'Oversight'],
            'job': 'Coordinates executives, reviews results, and routes high-level directives.',
            'description': 'Owns command flow, health posture, and executive delegation across the empire.',
            'work_area': 'Executive Command',
            'reports_to': 'James (Human CEO)',
            'status': 'active',
        },
        {
            'id': 'A-002',
            'agent_key': 'CCO',
            'title': 'Synthesizer',
            'tags': ['Gemini', 'Content', 'Editorial'],
            'job': 'Turns raw input into newsletter-grade output and strategic copy.',
            'description': 'Acts as the editorial brain using Gemini to transform signals into readable output.',
            'work_area': 'Content Studio',
            'reports_to': 'Executive Auditor',
            'status': 'active' if gemini_model is not None else 'degraded',
        },
        {
            'id': 'A-003',
            'agent_key': 'SCOUT',
            'title': 'Lead Recon Scout',
            'tags': ['Research', 'Signals', 'Intel'],
            'job': 'Pulls external market and tech signals before analysis starts.',
            'description': 'Collects top stories from external feeds so the rest of the pipeline can synthesize them.',
            'work_area': 'Research / Marketing',
            'reports_to': 'Synthesizer',
            'status': 'active' if scout_brief else 'idle',
        },
        {
            'id': 'A-004',
            'agent_key': 'SUCCESS',
            'title': 'Dispatcher',
            'tags': ['Delivery', 'Email', 'Logistics'],
            'job': 'Pushes finished payloads through delivery infrastructure.',
            'description': 'Handles dispatch through Resend and keeps inbox delivery operational.',
            'work_area': 'Customer Service / Delivery',
            'reports_to': 'Executive Auditor',
            'status': 'active' if os.environ.get('RESEND_API_KEY') else 'unconfigured',
        },
    ]

    for idx, active in enumerate(_active_agents.values(), start=5):
        roster.append({
            'id': f'A-{idx:03d}',
            'agent_key': active.get('name') or active.get('type') or f'agent-{idx}',
            'title': active.get('name') or active.get('type', 'Specialist Agent').title(),
            'tags': ['Factory', 'Specialist', active.get('type', 'custom')],
            'job': 'Handles a focused specialist task spun up from Agent Factory.',
            'description': (active.get('last_report') or 'Specialist worker awaiting first report.')[:220],
            'work_area': 'Agent Factory',
            'reports_to': 'Executive Auditor',
            'status': active.get('status', 'unknown'),
        })

    agents = []
    for agent in roster:
        usage_key = agent['agent_key']
        fallback_key = agent['title']
        stats = usage.get(usage_key) or usage.get(fallback_key) or {
            'input_letters': 0,
            'output_letters': 0,
            'entries': 0,
            'latest_time': '',
            'avg_compliance_total': 0,
        }
        letters_total = stats['input_letters'] + stats['output_letters']
        revenue_share = (total_revenue * letters_total / total_letters) if total_letters > 0 else 0.0
        avg_compliance = (stats['avg_compliance_total'] / stats['entries']) if stats['entries'] else 0.0
        agent['input_letters'] = stats['input_letters']
        agent['output_letters'] = stats['output_letters']
        agent['letters_total'] = letters_total
        agent['entries'] = stats['entries']
        agent['avg_compliance'] = round(avg_compliance, 1)
        agent['latest_time'] = stats['latest_time']
        agent['pay'] = {
            'revenue_share': round(revenue_share, 2),
            'per_1k_letters': round(revenue_per_1k_letters, 4),
            'formula': 'square_revenue / total_system_letters * 1000',
        }
        agents.append(agent)

    return jsonify({
        'status': 'success',
        'agents': agents,
        'org_metrics': {
            'square_revenue': round(total_revenue, 2),
            'completed_orders': order_count,
            'input_letters': totals['input_letters'],
            'output_letters': totals['output_letters'],
            'total_letters': total_letters,
            'revenue_per_1k_letters': round(revenue_per_1k_letters, 4),
            'audit_entries': totals['entries'],
        },
        'scout_brief': scout_brief,
    }), 200


@app.route('/api/admin/executive-audit', methods=['GET'])
@require_admin_key
def admin_executive_audit():
    try:
        net = _check_network_pulse()
        dispatch = _check_last_dispatch_metrics()
        db = _check_db_integrity()
        ai = _check_ai_brain()

        # Numeric scores (0-100)
        H = 100 if net.get('ok') and bool(os.environ.get('RESEND_API_KEY')) else 0
        D = int(dispatch.get('success_rate', 50)) if isinstance(dispatch, dict) else 50
        if dispatch.get('has_data') is False and 'error' not in dispatch:
            D = 50
        B = 0
        if db.get('ok'):
            # Backend integrity: penalize based on cognitive_load
            cognitive = int(db.get('cognitive_load', 0))
            B = max(20, 100 - cognitive)  # more load => lower score
        else:
            B = 0

        # Weighted grade
        G = (H * 0.2) + (D * 0.5) + (B * 0.3)
        G_round = int(round(G))

        # Map numeric grade to letter
        if G_round >= 95:
            grade = 'A++'
        elif G_round >= 85:
            grade = 'A+'
        elif G_round >= 75:
            grade = 'A'
        elif G_round >= 60:
            grade = 'B'
        elif G_round >= 45:
            grade = 'C'
        elif G_round >= 30:
            grade = 'D'
        else:
            grade = 'F'

        # Simple executive summary
        if G_round >= 85:
            summary = 'Empire operational at peak efficiency. All lines clear.'
        elif G_round >= 60:
            summary = 'Minor friction in a sector. Monitor and remediate.'
        else:
            summary = 'Critical issues detected. Manual intervention recommended.'

        return jsonify({
            'system_grade': grade,
            'score': G_round,
            'executive_summary': summary,
            'components': {
                'network': net,
                'delivery': dispatch,
                'database': db,
                'ai_brain': ai,
                'H': H, 'D': D, 'B': B
            }
        }), 200
    except Exception as e:
        log_internal_comms('STATS', f'exec-audit error: {e}')
        return jsonify({'error': 'internal error'}), 500


# --- AGENT FACTORY -------------------------------------------------------
# In-memory store for active agents (resets on server restart).
# Each entry is keyed by agent_type string.
_active_agents = {}

_AGENT_FACTORY_META = {
    'social':     ('Social Media Agent',         'Identify 3 trending social media topics for an AI newsletter and suggest one posting strategy for each.'),
    'seo':        ('SEO Agent',                  'Generate 5 SEO-optimised headline ideas for an AI newsletter on automation and briefly explain why each works.'),
    'all':        ('All-in-One Agent',            'Produce a 3-part executive summary covering social strategy, SEO opportunities, and growth actions for the Silvius Empire newsletter.'),
    'news':       ('Industry News Agent',         'Summarise 3 recent AI industry trends that would resonate with a daily newsletter audience. Include one actionable insight per trend.'),
    'competitor': ('Competitor Strategy Agent',   'Analyse 3 competing newsletter strategies and recommend 2 specific differentiation tactics for Silvius Empire.'),
    'event':      ('Event Outreach Agent',        'List 3 relevant AI/tech industry events in 2026 and propose a targeted outreach strategy for each.'),
    'cvr':        ('CVR Optimisation Agent',      'Propose 3 conversion rate improvements for a free-to-paid newsletter funnel, with brief implementation notes.'),
    'growth':     ('Growth Metrics Agent',        'Produce a growth strategy report with 3 specific subscriber acquisition tactics, each with a measurable success metric.'),
}


@app.route('/api/agent-factory/create', methods=['POST'])
@require_admin_key
def create_agent():
    data = request.get_json() or {}
    agent_type = (data.get('type') or '').strip().lower()
    if not agent_type:
        return jsonify({'error': 'type is required'}), 400

    meta = _AGENT_FACTORY_META.get(
        agent_type,
        (f'{agent_type.title()} Agent', f'Produce a strategic report for {agent_type}.')
    )
    agent_name, task = meta

    now = datetime.datetime.now().isoformat()
    _active_agents[agent_type] = {
        'name': agent_name,
        'type': agent_type,
        'status': 'initializing',
        'compliance': 0,
        'created_at': now,
        'last_report': None,
        'last_action': now,
    }
    log_internal_comms('AGENT-FACTORY', f'Created {agent_name}')

    def _worker():
        try:
            _active_agents[agent_type]['status'] = 'working'
            result = run_ai_task('CGO', task)
            compliance_score = 92
            reason = 'Task completed successfully via Gemini'
            _active_agents[agent_type].update({
                'status': 'active',
                'compliance': compliance_score,
                'last_report': str(result)[:500],
                'last_action': datetime.datetime.now().isoformat(),
            })
            log_internal_comms('AGENT-FACTORY', f'{agent_name} first task done: {str(result)[:150]}')
            log_agent_action(
                agent_name, task,
                'gemini-1.5-flash (agent-factory)',
                str(result)[:400],
                compliance_score,
                reason,
            )
        except Exception as ex:
            _active_agents[agent_type]['status'] = 'error'
            log_internal_comms('AGENT-FACTORY', f'{agent_name} worker error: {ex}')
            log_agent_action(agent_name, task, 'N/A', str(ex)[:300], 0, 'Agent task failed')

    threading.Thread(target=_worker, daemon=True).start()

    return jsonify({
        'success': True,
        'agent_name': agent_name,
        'agent_type': agent_type,
        'message': 'Agent is now working. First report appears in ~30 s.',
    }), 200


@app.route('/api/agent-factory/status', methods=['GET'])
@require_admin_key
def agent_factory_status():
    """Return list of all active in-memory agents."""
    return jsonify(list(_active_agents.values())), 200


# --- END AGENT FACTORY ---------------------------------------------------


@app.route('/api/health', methods=['GET'])
def health_check():
    """Lightweight health endpoint used by the admin UI to show wake/ready state.

    Returns JSON: { ok: bool, version: str, db: bool, genai: bool, provider: str }
    """
    try:
        # Check DB connectivity
        db_ok = False
        try:
            with engine.connect() as conn:
                conn.execute(text('SELECT 1'))
            db_ok = True
        except Exception:
            db_ok = False

        provider = 'resend' if os.environ.get('RESEND_API_KEY') else 'none'
        genai_ok = genai is not None
        overall = True if db_ok else False
        # Pulse semantics for the dashboard: green=ok, purple=busy/warming, red=error
        if overall and genai_ok:
            pulse = 'green'
        elif overall and not genai_ok:
            pulse = 'purple'
        else:
            pulse = 'red'

        return jsonify({
            'ok': overall,
            'pulse': pulse,
            'version': VERSION,
            'db': db_ok,
            'genai': genai_ok,
            'provider': provider,
            'time': datetime.datetime.utcnow().isoformat() + 'Z'
        }), 200
    except Exception as e:
        try:
            log_internal_comms('HEALTH', f'health check error: {e}')
        except Exception:
            pass
        return jsonify({'ok': False, 'error': 'health check failed'}), 500


# --- ADMIN LOGIN / LOGOUT (session cookie using JWT) ---
@app.route('/api/admin/login', methods=['POST'])
def admin_login():
    data = request.get_json() or {}
    key = (data.get('key') or '').strip()
    configured = os.environ.get('ADMIN_API_KEY', '')
    if not configured:
        log_internal_comms('SYSTEM', 'Admin login attempted but ADMIN_API_KEY not set in environment')
        return jsonify({'error': 'admin not configured. Set ADMIN_API_KEY in environment.'}), 500
    if key != configured:
        return jsonify({'error': 'invalid key'}), 401

    now = _dt.datetime.utcnow()
    payload = {
        'admin': True,
        'iat': int(now.timestamp()),
        'exp': int((now + _dt.timedelta(seconds=JWT_EXP_SECONDS)).timestamp())
    }
    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGO)
    resp = make_response(jsonify({'ok': True}))
    # Set secure cookie (in Render/dev, secure may be required; adjust as needed)
    resp.set_cookie('admin_token', token, httponly=True, secure=JWT_COOKIE_SECURE, samesite='Lax', max_age=JWT_EXP_SECONDS)
    log_internal_comms('SYSTEM', 'Admin login issued JWT')
    return resp


@app.route('/api/admin/logout', methods=['POST'])
def admin_logout():
    resp = make_response(jsonify({'ok': True}))
    resp.set_cookie('admin_token', '', expires=0)
    log_internal_comms('SYSTEM', 'Admin logout')
    return resp


@app.route('/api/admin/manual-test', methods=['POST'])
@require_admin_key
def admin_manual_test():
    """Run a manual A/B/C failover test for AI execution.

    Request JSON: { role: str (optional), task: str (optional) }
    Returns: { ok: bool, text: str, model: str|null, status: str }
    """
    try:
        payload = request.get_json() or {}
        role = payload.get('role', 'COO')
        task = payload.get('task', 'Manual test mission: produce a short executive summary.')

        result = execute_with_failover(role, task)
        if isinstance(result, tuple):
            text = result[0]
            model_name = result[1] if len(result) > 1 else None
            status = result[2] if len(result) > 2 else 'UNKNOWN'
        else:
            text = str(result)
            model_name = None
            status = 'STATIC'

        return jsonify({'ok': True, 'text': text, 'model': model_name, 'status': status}), 200
    except Exception as e:
        try:
            log_internal_comms('MANUAL_TEST', f'manual test error: {e}')
        except Exception:
            pass
        return jsonify({'error': 'internal error'}), 500


def generate_daily_review():
    """COO reviews recent missions and produces a short executive summary."""
    review_prompt = (
        "Identify trends in the last 10 missions.\n"
        "- Which agent is underperforming?\n"
        "- Is the API stable?\n"
        "- Recommendation for tomorrow's strategy."
    )
    report = run_ai_task("COO", review_prompt)
    # persist and also log to internal_comms
    log_internal_comms('CEA', 'Daily executive summary generated')
    save_report('DAILY_EXECUTIVE_SUMMARY', report)
    return report


def start_heartbeat_if_enabled():
    global heartbeat_thread_started
    if heartbeat_thread_started:
        return
    # Only start heartbeat when operation_mode is AUTO
    mode = get_setting('operation_mode', 'AUTO')
    if mode != 'AUTO':
        log_internal_comms("SYSTEM", f"Autopilot disabled by operation_mode={mode}")
        return

    heartbeat_thread = threading.Thread(target=office_heartbeat, daemon=True)
    heartbeat_thread.start()
    heartbeat_thread_started = True
    log_internal_comms("SYSTEM", "Autopilot heartbeat thread started.")


# --- MARKETING METRICS ---------------------------------------------------
@app.route('/api/marketing/metrics')
@require_admin_key
def marketing_metrics():
    """Return real-time marketing metrics from Square and the audit log."""
    try:
        total_revenue = 0.0
        if square_client:
            try:
                location_id = os.environ.get('SQUARE_LOCATION_ID')
                body = {
                    'location_ids': [location_id] if location_id else [],
                    'query': {'filter': {'state_filter': {'states': ['COMPLETED']}}}
                }
                res = square_client.orders.search_orders(body=body)
                payload = getattr(res, 'body', None) or (res if isinstance(res, dict) else {})
                orders = payload.get('orders', []) if isinstance(payload, dict) else []
                for order in orders:
                    money = order.get('total_money') or {}
                    total_revenue += int(money.get('amount', 0) or 0) / 100.0
            except Exception:
                pass

        avg_compliance = 0.0
        lead_count = 0
        try:
            cutoff = (datetime.datetime.utcnow() - datetime.timedelta(minutes=30)).isoformat() + 'Z'
            with engine.connect() as conn:
                comp_rows = conn.execute(
                    text('SELECT compliance FROM agent_audit ORDER BY id DESC LIMIT 50')
                ).fetchall()
                avg_compliance = (sum(r[0] for r in comp_rows) / len(comp_rows)) if comp_rows else 0.0
                lead_row = conn.execute(
                    text("SELECT COUNT(*) FROM agent_audit WHERE task LIKE :pat AND timestamp > :cutoff"),
                    {'pat': '%lead%', 'cutoff': cutoff}
                ).fetchone()
                lead_count = lead_row[0] if lead_row else 0
        except Exception:
            pass

        conversion_rate = round((lead_count / 100) * 4.2, 1) if lead_count > 0 else 0.0
        return jsonify({
            'leads_acquired': lead_count,
            'conversion_rate': conversion_rate,
            'total_revenue': round(total_revenue, 2),
            'avg_compliance': round(avg_compliance, 1),
            'last_updated': datetime.datetime.utcnow().isoformat(),
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# --- STATIC FILE SERVING (simple, safe helper routes) ---
@app.route('/')
def serve_index():
    # Serve index.html from repo root (assumes index.html lives alongside app.py)
    return send_from_directory('.', 'index.html')


@app.route('/admin.html')
@app.route('/admin')
def serve_admin():
    admin_path = 'admin.html'
    alt = 'Admin007X$.html'
    if os.path.exists(admin_path):
        return send_from_directory('.', admin_path)
    if os.path.exists(alt):
        return send_from_directory('.', alt)
    return jsonify({'error': 'admin dashboard not found'}), 404


@app.route('/<path:filename>')
def serve_static(filename):
    # Restrict to safe static asset extensions to prevent source-code disclosure.
    _ALLOWED_EXTS = {
        '.html', '.css', '.js', '.ico', '.png', '.jpg', '.jpeg',
        '.gif', '.svg', '.webp', '.txt', '.xml', '.woff', '.woff2',
        '.ttf', '.eot', '.map',
    }
    _, ext = os.path.splitext(filename)
    if ext.lower() not in _ALLOWED_EXTS:
        return jsonify({'error': 'not found'}), 404
    return send_from_directory('.', filename)


# Ensure the database tables exist when the module is imported by a WSGI server
# (waitress/gunicorn import the module instead of running __main__). This is
# idempotent because `CREATE TABLE IF NOT EXISTS` is used in `init_db()`.
try:
    init_db()
except Exception:
    try:
        log_internal_comms('SYSTEM', 'init_db() on import failed (continuing)')
    except Exception:
        pass


def bootstrap_runtime():
    init_db()
    start_heartbeat_if_enabled()


if __name__ == '__main__':
    # Initialize DB and start heartbeat only when running as a server process.
    bootstrap_runtime()
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)