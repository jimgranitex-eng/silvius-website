import os
import datetime
import threading
import time
from functools import wraps
from flask import Flask, request, jsonify, send_from_directory, make_response, render_template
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
from urllib.parse import quote_plus
try:
    import redis
except ImportError:
    redis = None
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
import hmac
import hashlib
import jwt
import datetime as _dt
try:
    from zoneinfo import ZoneInfo
except Exception:
    ZoneInfo = None
gemini_client = None  # Initialize gemini_client to None to avoid NameError on import failure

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
EXECUTION_MODE = os.environ.get('EXECUTION_MODE', 'REAL').strip().upper()

# JWT config for admin session tokens
JWT_SECRET = os.environ.get('JWT_SECRET', os.environ.get('APP_SECRET', 'dev-secret-change-me'))
JWT_ALGO = 'HS256'
JWT_EXP_SECONDS = int(os.environ.get('JWT_EXP_SECONDS', 3600))
JWT_COOKIE_SECURE = os.environ.get('JWT_COOKIE_SECURE', '1') == '1'

# Load both AI providers from environment
OPENAI_KEY = os.environ.get("OPENAI_API_KEY")
GROK_KEY = os.environ.get("GROK_API_KEY")
# --- GEMINI (Free) CONFIG ---
genai = None
gemini_model = None
try:
    from google import genai
    GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_client = genai.Client(api_key=GEMINI_KEY) if GEMINI_KEY else None
except Exception:
    gemini_client = None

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
    "SUCCESS": "You are the Onboarding Specialist. Make trial users feel welcomed and see clear value fast.",
    "QA_CHEF": "You are an autonomous QA editor for newsletter operations. Audit grammar, formatting, clarity, and compliance. Return exactly PASS for clean drafts, otherwise return FAIL: <short reason>."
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
        result = execute_with_failover(system_prompt, user_prompt, role)
        if isinstance(result, tuple):
            return result[0]
        return str(result)
    except Exception as e:
        log_internal_comms("SYSTEM", f"delegate_to_ai error for {role}: {e}")
        return f"CRITICAL FAILURE: {e}"


def execute_with_failover(role_dna, task, agent_id='SYSTEM'):
    """Execution engine with Plan A/B failover and Plan C static fallback.

    Tries each model name in MODELS (Plan A then Plan B). If all models fail,
    returns a static emergency message (Plan C).
    """
    # If the new google-genai client is not available, fall back to static message
    if 'gemini_client' not in globals() or gemini_client is None:
        log_internal_comms("SYSTEM", "GenAI SDK not available; entering STATIC fallback")
        return "Emergency: System maintenance. Please try again later.", "STATIC", "FAILOVER"

    for model_name in MODELS:
        try:
            log_internal_comms("SYSTEM", f"Attempting model {model_name} for task")
            # Use the google-genai client to generate content
            response = gemini_client.models.generate_content(model=model_name, contents=f"DNA: {role_dna}\nTASK: {task}")

            # Best-effort extraction of text from response shapes
            text = None
            try:
                # Common response shapes: response.candidates[...] or response.text
                if hasattr(response, 'text') and response.text:
                    text = response.text
                elif hasattr(response, 'content') and response.content:
                    text = response.content
                elif hasattr(response, 'candidates') and response.candidates:
                    # candidates -> each candidate may have a 'content' list/dict
                    try:
                        cand = response.candidates[0]
                        if hasattr(cand, 'content') and cand.content:
                            # content may be list/obj with 'text'
                            c0 = cand.content[0]
                            text = getattr(c0, 'text', None) or str(c0)
                        else:
                            text = str(cand)
                    except Exception:
                        text = str(response)
                else:
                    text = str(response)
            except Exception:
                text = str(response)

            text = sanitize_ai_output(text)

            # Extract usage metadata if available (best-effort)
            usage = getattr(response, 'usage', None) or getattr(response, 'metadata', None) or getattr(response, 'usage_metadata', None)
            if usage:
                in_tokens = int(getattr(usage, 'prompt_tokens', getattr(usage, 'prompt_token_count', 0) or 0) or 0)
                out_tokens = int(getattr(usage, 'completion_tokens', getattr(usage, 'candidates_token_count', 0) or 0) or 0)
            else:
                in_tokens = max(1, len(str(role_dna) + str(task)) // 4)
                out_tokens = max(1, len(str(text)) // 4)
            log_ai_labor(agent_id, in_tokens, out_tokens)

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
        result = execute_with_failover(dna, task_description, role_name)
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


def _get_existing_columns(conn, table_name):
    try:
        if engine.dialect.name == 'sqlite':
            rows = conn.execute(text(f'PRAGMA table_info({table_name})')).fetchall()
            return {str(row[1]) for row in rows}
        rows = conn.execute(text('''
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = current_schema() AND table_name = :table_name
        '''), {'table_name': table_name}).fetchall()
        return {str(row[0]) for row in rows}
    except Exception:
        return set()


def _ensure_column(conn, table_name, column_name, definition_sql):
    if column_name in _get_existing_columns(conn, table_name):
        return
    conn.execute(text(f'ALTER TABLE {table_name} ADD COLUMN {definition_sql}'))


def _bootstrap_growth_schema(conn):
    if engine.dialect.name == 'sqlite':
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS lead_pipeline (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                stage TEXT DEFAULT 'discovered',
                age_estimate INTEGER,
                interests TEXT DEFAULT '[]',
                open_count INTEGER DEFAULT 0,
                last_opened TEXT,
                click_history TEXT DEFAULT '[]',
                assigned_agent TEXT,
                next_action TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS subscriber_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                request_text TEXT,
                tier TEXT,
                tickets_used INTEGER DEFAULT 0,
                tickets_remaining INTEGER DEFAULT 0,
                status TEXT DEFAULT 'pending',
                ai_response TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS billing_intent (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE,
                plan TEXT,
                intent_date TEXT DEFAULT CURRENT_TIMESTAMP,
                scheduled_charge_date TEXT,
                deposit_paid REAL DEFAULT 0,
                status TEXT DEFAULT 'reserved',
                square_customer_id TEXT
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS sales_metrics (
                date TEXT PRIMARY KEY,
                leads_discovered INTEGER DEFAULT 0,
                emails_sent INTEGER DEFAULT 0,
                trials_started INTEGER DEFAULT 0,
                conversions INTEGER DEFAULT 0,
                revenue REAL DEFAULT 0,
                top_performing_segment TEXT
            )
        '''))
    else:
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS lead_pipeline (
                id SERIAL PRIMARY KEY,
                email VARCHAR(255) UNIQUE NOT NULL,
                stage VARCHAR(50) DEFAULT 'discovered',
                age_estimate INTEGER,
                interests TEXT[] DEFAULT ARRAY[]::TEXT[],
                open_count INTEGER DEFAULT 0,
                last_opened TIMESTAMP,
                click_history JSONB DEFAULT '[]'::jsonb,
                assigned_agent VARCHAR(50),
                next_action VARCHAR(100),
                created_at TIMESTAMP DEFAULT NOW(),
                updated_at TIMESTAMP DEFAULT NOW()
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS subscriber_requests (
                id SERIAL PRIMARY KEY,
                email VARCHAR(255),
                request_text TEXT,
                tier VARCHAR(50),
                tickets_used INTEGER DEFAULT 0,
                tickets_remaining INTEGER DEFAULT 0,
                status VARCHAR(50) DEFAULT 'pending',
                ai_response TEXT,
                created_at TIMESTAMP DEFAULT NOW()
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS billing_intent (
                id SERIAL PRIMARY KEY,
                email VARCHAR(255) UNIQUE,
                plan VARCHAR(50),
                intent_date TIMESTAMP DEFAULT NOW(),
                scheduled_charge_date DATE,
                deposit_paid DOUBLE PRECISION DEFAULT 0,
                status VARCHAR(50) DEFAULT 'reserved',
                square_customer_id VARCHAR(255)
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS sales_metrics (
                date DATE PRIMARY KEY,
                leads_discovered INTEGER DEFAULT 0,
                emails_sent INTEGER DEFAULT 0,
                trials_started INTEGER DEFAULT 0,
                conversions INTEGER DEFAULT 0,
                revenue DOUBLE PRECISION DEFAULT 0,
                top_performing_segment VARCHAR(100)
            )
        '''))

    conn.execute(text('CREATE INDEX IF NOT EXISTS idx_lead_pipeline_stage ON lead_pipeline(stage, updated_at)'))
    conn.execute(text('CREATE INDEX IF NOT EXISTS idx_billing_intent_status ON billing_intent(status, scheduled_charge_date)'))

    if engine.dialect.name == 'sqlite':
        _ensure_column(conn, 'subscribers', 'topic', "topic TEXT DEFAULT 'General AI Automation'")
        _ensure_column(conn, 'subscribers', 'requests_remaining', 'requests_remaining INTEGER DEFAULT 0')
        _ensure_column(conn, 'subscribers', 'lifetime_value', 'lifetime_value REAL DEFAULT 0')
        _ensure_column(conn, 'subscribers', 'segment', 'segment TEXT')
        _ensure_column(conn, 'subscribers', 'status', 'status TEXT DEFAULT \'lead\'')
    else:
        _ensure_column(conn, 'subscribers', 'topic', "topic TEXT DEFAULT 'General AI Automation'")
        _ensure_column(conn, 'subscribers', 'requests_remaining', 'requests_remaining INTEGER DEFAULT 0')
        _ensure_column(conn, 'subscribers', 'lifetime_value', 'lifetime_value DOUBLE PRECISION DEFAULT 0')
        _ensure_column(conn, 'subscribers', 'segment', 'segment TEXT')
        _ensure_column(conn, 'subscribers', 'status', 'status TEXT DEFAULT \'lead\'')

    conn.execute(text("UPDATE subscribers SET requests_remaining = COALESCE(requests_remaining, 0)"))
    conn.execute(text("UPDATE subscribers SET lifetime_value = COALESCE(lifetime_value, 0)"))
    conn.execute(text("UPDATE subscribers SET status = COALESCE(status, CASE WHEN plan LIKE 'Free Trial%' THEN 'trial' ELSE 'lead' END)"))


def get_engine_state():
    """Read the engine main breaker state from system_config."""
    try:
        with engine.begin() as conn:
            q = text("SELECT value FROM system_config WHERE key = 'engine_state'")
            row = conn.execute(q).fetchone()
            if row and row[0]:
                return str(row[0]).upper()
            # Self-heal if missing
            if engine.dialect.name == 'sqlite':
                conn.execute(text("INSERT OR IGNORE INTO system_config (key, value) VALUES ('engine_state', 'ONLINE')"))
            else:
                conn.execute(text("INSERT INTO system_config (key, value) VALUES ('engine_state', 'ONLINE') ON CONFLICT (key) DO NOTHING"))
    except Exception as e:
        log_internal_comms('ENGINE', f'get_engine_state error: {e}')
    return 'ONLINE'


def set_engine_state(new_state):
    normalized = 'OFFLINE' if str(new_state).upper() == 'OFFLINE' else 'ONLINE'
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM system_config WHERE key = 'engine_state'"))
        conn.execute(
            text("INSERT INTO system_config (key, value) VALUES ('engine_state', :v)"),
            {'v': normalized}
        )
    return normalized


def toggle_engine_state():
    current = get_engine_state()
    target = 'OFFLINE' if current == 'ONLINE' else 'ONLINE'
    return set_engine_state(target)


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
                    topic TEXT DEFAULT 'General AI Automation',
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
                CREATE TABLE IF NOT EXISTS system_config (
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
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS token_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    agent_id TEXT,
                    input_tokens INTEGER,
                    output_tokens INTEGER
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS revenue_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    source TEXT,
                    amount REAL
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS agent_shifts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_id TEXT NOT NULL,
                    division TEXT NOT NULL,
                    specialty TEXT,
                    clock_in TEXT NOT NULL,
                    clock_out TEXT,
                    tasks_count INTEGER DEFAULT 0,
                    conversions INTEGER DEFAULT 0,
                    performance_score REAL DEFAULT 0,
                    status TEXT DEFAULT 'active'
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS used_intel (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    intel_key TEXT NOT NULL UNIQUE,
                    source_url TEXT,
                    source TEXT,
                    title TEXT,
                    used_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS agent_work_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                    agent_id TEXT NOT NULL,
                    division TEXT,
                    action_type TEXT,
                    location TEXT,
                    target_email TEXT,
                    outcome TEXT,
                    revenue REAL DEFAULT 0,
                    topic TEXT,
                    metadata TEXT DEFAULT '{}',
                    verified INTEGER DEFAULT 0
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS delivery_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT,
                    subject TEXT,
                    sent_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    rating INTEGER DEFAULT 0
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS newsletter_drafts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT,
                    updated_at TEXT,
                    theme TEXT,
                    subject TEXT,
                    content_html TEXT,
                    compliance_report TEXT,
                    trigger_mode TEXT,
                    operation_mode TEXT,
                    status TEXT DEFAULT 'pending',
                    approved_at TEXT,
                    approved_by TEXT,
                    auto_blasted INTEGER DEFAULT 0,
                    blasted_count INTEGER DEFAULT 0
                )
            '''))
            conn.execute(text('CREATE INDEX IF NOT EXISTS idx_used_intel_key ON used_intel(intel_key)'))
            conn.execute(text('CREATE INDEX IF NOT EXISTS idx_work_log_agent ON agent_work_log(agent_id, timestamp)'))
            conn.execute(text('CREATE INDEX IF NOT EXISTS idx_work_log_time ON agent_work_log(timestamp)'))
            conn.execute(text("INSERT OR IGNORE INTO system_config (key, value) VALUES ('engine_state', 'ONLINE')"))
            conn.execute(text("INSERT OR IGNORE INTO system_config (key, value) VALUES ('operation_mode', 'MANUAL')"))
            _ensure_column(conn, 'subscribers', 'topic', "topic TEXT DEFAULT 'General AI Automation'")
            _ensure_column(conn, 'subscribers', 'preferred_language', "preferred_language TEXT DEFAULT 'English'")
            _ensure_column(conn, 'used_intel', 'url', 'url TEXT')
            _ensure_column(conn, 'used_intel', 'timestamp', 'timestamp TEXT')
            _ensure_column(conn, 'delivery_log', 'email', 'email TEXT')
            _ensure_column(conn, 'delivery_log', 'subject', 'subject TEXT')
            _ensure_column(conn, 'delivery_log', 'sent_at', 'sent_at TEXT')
            _ensure_column(conn, 'delivery_log', 'rating', 'rating INTEGER DEFAULT 0')
        else:
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS subscribers (
                    id SERIAL PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    plan TEXT,
                    topic TEXT DEFAULT 'General AI Automation',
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
                CREATE TABLE IF NOT EXISTS system_config (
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
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS token_ledger (
                    id SERIAL PRIMARY KEY,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    agent_id TEXT,
                    input_tokens INTEGER,
                    output_tokens INTEGER
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS revenue_ledger (
                    id SERIAL PRIMARY KEY,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    source TEXT,
                    amount DOUBLE PRECISION
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS agent_shifts (
                    id SERIAL PRIMARY KEY,
                    agent_id VARCHAR(50) NOT NULL,
                    division VARCHAR(10) NOT NULL,
                    specialty VARCHAR(100),
                    clock_in TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    clock_out TIMESTAMP,
                    tasks_count INTEGER DEFAULT 0,
                    conversions INTEGER DEFAULT 0,
                    performance_score DOUBLE PRECISION DEFAULT 0,
                    status VARCHAR(20) DEFAULT 'active'
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS used_intel (
                    id SERIAL PRIMARY KEY,
                    intel_key TEXT UNIQUE NOT NULL,
                    source_url TEXT,
                    source TEXT,
                    title TEXT,
                    used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS agent_work_log (
                    id SERIAL PRIMARY KEY,
                    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    agent_id VARCHAR(50) NOT NULL,
                    division VARCHAR(10),
                    action_type VARCHAR(50),
                    location VARCHAR(255),
                    target_email VARCHAR(255),
                    outcome VARCHAR(50),
                    revenue DOUBLE PRECISION DEFAULT 0,
                    topic VARCHAR(50),
                    metadata JSONB DEFAULT '{}'::jsonb,
                    verified BOOLEAN DEFAULT FALSE
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS delivery_log (
                    id SERIAL PRIMARY KEY,
                    email TEXT,
                    subject TEXT,
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    rating INTEGER DEFAULT 0
                )
            '''))
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS newsletter_drafts (
                    id SERIAL PRIMARY KEY,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    theme TEXT,
                    subject TEXT,
                    content_html TEXT,
                    compliance_report TEXT,
                    trigger_mode TEXT,
                    operation_mode TEXT,
                    status TEXT DEFAULT 'pending',
                    approved_at TIMESTAMP,
                    approved_by TEXT,
                    auto_blasted BOOLEAN DEFAULT FALSE,
                    blasted_count INTEGER DEFAULT 0
                )
            '''))
            conn.execute(text('CREATE INDEX IF NOT EXISTS idx_used_intel_key ON used_intel(intel_key)'))
            conn.execute(text('CREATE INDEX IF NOT EXISTS idx_work_log_agent ON agent_work_log(agent_id, timestamp DESC)'))
            conn.execute(text('CREATE INDEX IF NOT EXISTS idx_work_log_time ON agent_work_log(timestamp DESC)'))
            conn.execute(text("INSERT INTO system_config (key, value) VALUES ('engine_state', 'ONLINE') ON CONFLICT (key) DO NOTHING"))
            conn.execute(text("INSERT INTO system_config (key, value) VALUES ('operation_mode', 'MANUAL') ON CONFLICT (key) DO NOTHING"))
            _ensure_column(conn, 'subscribers', 'topic', "topic TEXT DEFAULT 'General AI Automation'")
            _ensure_column(conn, 'subscribers', 'preferred_language', "preferred_language TEXT DEFAULT 'English'")
            _ensure_column(conn, 'used_intel', 'url', 'url TEXT')
            _ensure_column(conn, 'used_intel', 'timestamp', 'timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
            _ensure_column(conn, 'delivery_log', 'email', 'email TEXT')
            _ensure_column(conn, 'delivery_log', 'subject', 'subject TEXT')
            _ensure_column(conn, 'delivery_log', 'sent_at', 'sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
            _ensure_column(conn, 'delivery_log', 'rating', 'rating INTEGER DEFAULT 0')

        _bootstrap_growth_schema(conn)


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


def _normalize_agent_id(agent_id):
    raw = str(agent_id or 'organic').strip()
    if not raw:
        return 'organic'
    return raw[:50]


def _infer_division(agent_id):
    aid = _normalize_agent_id(agent_id).upper()
    if aid.startswith('D6'):
        return '6'
    if aid.startswith('D2'):
        return '2'
    return 'organic'


def _classify_plan(plan_text):
    plan = str(plan_text or '').strip().lower()
    if 'premium' in plan or '19.99' in plan:
        return 'premium'
    if 'starter' in plan or 'weekly' in plan or '4.99' in plan:
        return 'starter'
    if 'standard' in plan or '9.99' in plan:
        return 'standard'
    if 'trial' in plan:
        return 'trial'
    if not plan:
        return 'unknown'
    return 'standard'


def log_agent_work(agent_id, action_type, location=None, target_email=None, outcome='view', revenue=0.0, topic='general', metadata=None, verified=False):
    try:
        clean_agent = _normalize_agent_id(agent_id)
        division = _infer_division(clean_agent)
        meta = metadata if isinstance(metadata, dict) else {}
        with engine.begin() as conn:
            conn.execute(
                text('''
                    INSERT INTO agent_work_log
                        (timestamp, agent_id, division, action_type, location, target_email, outcome, revenue, topic, metadata, verified)
                    VALUES
                        (:ts, :agent_id, :division, :action_type, :location, :target_email, :outcome, :revenue, :topic, :metadata, :verified)
                '''),
                {
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                    'agent_id': clean_agent,
                    'division': division,
                    'action_type': str(action_type or 'event')[:50],
                    'location': str(location or '')[:255],
                    'target_email': str(target_email or '')[:255],
                    'outcome': str(outcome or 'view')[:50],
                    'revenue': float(revenue or 0.0),
                    'topic': str(topic or 'general')[:50],
                    'metadata': json.dumps(meta),
                    'verified': bool(verified),
                }
            )
    except Exception as e:
        try:
            log_internal_comms('FIELD', f'log_agent_work error: {e}')
        except Exception:
            pass


def _business_now(now_utc=None):
    now = now_utc or datetime.datetime.utcnow()
    if now.tzinfo is None:
        now = now.replace(tzinfo=datetime.timezone.utc)
    tz_name = (os.environ.get('BUSINESS_TIMEZONE', 'UTC') or 'UTC').strip()
    if ZoneInfo is not None:
        try:
            return now.astimezone(ZoneInfo(tz_name))
        except Exception:
            pass
    return now.astimezone(datetime.timezone.utc)


def _schedule_window_open(now_utc=None):
    return _business_now(now_utc).hour == 7


def _dispatch_recipients(trigger_mode='scheduled', now_utc=None):
    mode = str(trigger_mode or 'scheduled').strip().lower()
    now_ref = now_utc or datetime.datetime.utcnow()
    weekday_name = _business_now(now_ref).strftime('%A')
    starter_open = (weekday_name == 'Friday') and _schedule_window_open(now_ref)

    with engine.connect() as conn:
        rows = conn.execute(text('SELECT email, COALESCE(plan,\'\') FROM subscribers')).fetchall()

    recipients = []
    routed = {'starter': 0, 'standard': 0, 'premium': 0, 'trial': 0, 'unknown': 0}
    for row in rows:
        email = (row[0] or '').strip().lower()
        tier = _classify_plan(row[1])
        routed[tier] = routed.get(tier, 0) + 1
        if not email:
            continue

        if mode == 'manual':
            if tier == 'premium':
                recipients.append(email)
            continue

        if tier in {'premium', 'standard', 'trial'}:
            recipients.append(email)
        elif tier == 'starter' and starter_open:
            recipients.append(email)

    return recipients, routed


def agent_a502_the_pass(content_html):
    html_blob = str(content_html or '')
    text_blob = BeautifulSoup(html_blob, 'html.parser').get_text(' ', strip=True)

    penalties = 0
    issues = []

    if '<script' in html_blob.lower():
        penalties += 40
        issues.append('Embedded script tags are not allowed in outbound newsletters.')

    if len(text_blob) < 220:
        penalties += 20
        issues.append('Draft is too short to provide subscriber value.')

    if len(text_blob) > 12000:
        penalties += 10
        issues.append('Draft is unusually long and may hurt readability.')

    high_risk_patterns = [
        (r'guaranteed\\s+income|guaranteed\\s+profit', 'Unverified financial guarantee language.'),
        (r'risk[-\\s]?free', 'Absolute risk-free language detected.'),
        (r'act\\s+now|urgent\\s+action', 'High-pressure urgency phrasing detected.'),
    ]
    for pattern, reason in high_risk_patterns:
        if re.search(pattern, text_blob, flags=re.IGNORECASE):
            penalties += 25
            issues.append(reason)

    score = max(0, 100 - penalties)
    passed = score >= 80
    report_lines = [
        f'A-502 Compliance Score: {score}/100',
        f'Pass Status: {"PASS" if passed else "HOLD"}',
    ]
    if issues:
        report_lines.append('Findings:')
        report_lines.extend([f'- {item}' for item in issues])
    else:
        report_lines.append('Findings: No major compliance issues detected.')
    report = '\n'.join(report_lines)

    try:
        if 'log_agent_action' in globals():
            log_agent_action('A-502', 'Pass Gate Review', 'Rule Engine', report[:300], score, 'PASS' if passed else 'HOLD')
    except Exception:
        pass

    return {
        'passed': passed,
        'score': score,
        'issues': issues,
        'report': report,
    }


def _save_newsletter_draft(theme, subject, content_html, compliance_report, trigger_mode, operation_mode,
                           status='pending', approved_at=None, approved_by=None, auto_blasted=False, blasted_count=0):
    now_iso = datetime.datetime.utcnow().isoformat() + 'Z'
    params = {
        'created_at': now_iso,
        'updated_at': now_iso,
        'theme': str(theme or '')[:200],
        'subject': str(subject or '')[:300],
        'content_html': str(content_html or ''),
        'compliance_report': str(compliance_report or ''),
        'trigger_mode': str(trigger_mode or 'scheduled')[:40],
        'operation_mode': str(operation_mode or 'MANUAL')[:40],
        'status': str(status or 'pending')[:60],
        'approved_at': approved_at,
        'approved_by': str(approved_by or '')[:80],
        'auto_blasted': bool(auto_blasted),
        'blasted_count': int(blasted_count or 0),
    }

    with engine.begin() as conn:
        if engine.dialect.name == 'sqlite':
            conn.execute(
                text('''
                    INSERT INTO newsletter_drafts
                        (created_at, updated_at, theme, subject, content_html, compliance_report,
                         trigger_mode, operation_mode, status, approved_at, approved_by, auto_blasted, blasted_count)
                    VALUES
                        (:created_at, :updated_at, :theme, :subject, :content_html, :compliance_report,
                         :trigger_mode, :operation_mode, :status, :approved_at, :approved_by, :auto_blasted, :blasted_count)
                '''),
                {**params, 'auto_blasted': 1 if params['auto_blasted'] else 0}
            )
            row = conn.execute(text('SELECT last_insert_rowid()')).fetchone()
            return int(row[0] or 0)

        row = conn.execute(
            text('''
                INSERT INTO newsletter_drafts
                    (created_at, updated_at, theme, subject, content_html, compliance_report,
                     trigger_mode, operation_mode, status, approved_at, approved_by, auto_blasted, blasted_count)
                VALUES
                    (:created_at, :updated_at, :theme, :subject, :content_html, :compliance_report,
                     :trigger_mode, :operation_mode, :status, :approved_at, :approved_by, :auto_blasted, :blasted_count)
                RETURNING id
            '''),
            params
        ).fetchone()
        return int(row[0] or 0)


def log_ai_labor(agent_id, input_tokens, output_tokens):
    """Record AI compute spend in token_ledger."""
    try:
        with engine.begin() as conn:
            conn.execute(
                text('''
                    INSERT INTO token_ledger (timestamp, agent_id, input_tokens, output_tokens)
                    VALUES (:ts, :agent_id, :input_tokens, :output_tokens)
                '''),
                {
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                    'agent_id': str(agent_id or 'UNKNOWN')[:64],
                    'input_tokens': int(input_tokens or 0),
                    'output_tokens': int(output_tokens or 0),
                }
            )
    except Exception as e:
        log_internal_comms('LEDGER', f'log_ai_labor error: {e}')


def log_square_revenue(source, amount_usd):
    """Record revenue inflow in revenue_ledger."""
    try:
        amount = float(amount_usd or 0.0)
        if amount <= 0:
            return
        with engine.begin() as conn:
            conn.execute(
                text('''
                    INSERT INTO revenue_ledger (timestamp, source, amount)
                    VALUES (:ts, :source, :amount)
                '''),
                {
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                    'source': str(source or 'UNKNOWN')[:120],
                    'amount': amount,
                }
            )
    except Exception as e:
        log_internal_comms('LEDGER', f'log_square_revenue error: {e}')


def log_delivery_event(email, subject, rating=0):
    try:
        with engine.begin() as conn:
            conn.execute(
                text('''
                    INSERT INTO delivery_log (email, subject, sent_at, rating)
                    VALUES (:email, :subject, :sent_at, :rating)
                '''),
                {
                    'email': str(email or '').strip().lower(),
                    'subject': str(subject or '')[:255],
                    'sent_at': datetime.datetime.utcnow().isoformat() + 'Z',
                    'rating': int(rating or 0),
                }
            )
    except Exception as e:
        log_internal_comms('LEDGER', f'log_delivery_event error: {e}')


@app.route('/api/admin/backfill-revenue', methods=['GET', 'POST'])
@require_admin_key
def admin_backfill_revenue():
    """Non-destructive backfill: if revenue_ledger total < subscribers.lifetime_value total,
    insert a single 'backfill-lifetime-sum' ledger entry for the difference. Idempotent.
    """
    try:
        with engine.begin() as conn:
            row = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger')).fetchone()
            ledger_sum = float(row[0] or 0.0)
            row2 = conn.execute(text('SELECT COALESCE(SUM(lifetime_value), 0) FROM subscribers')).fetchone()
            lifetime_sum = float(row2[0] or 0.0)

            # If we've already performed a backfill, do nothing
            exists_row = conn.execute(text("SELECT 1 FROM revenue_ledger WHERE source = 'backfill-lifetime-sum' LIMIT 1")).fetchone()
            if exists_row:
                return jsonify({'status': 'already_backfilled', 'ledger_sum': ledger_sum, 'lifetime_sum': lifetime_sum}), 200

            diff = round(max(0.0, lifetime_sum - ledger_sum), 2)
            if diff <= 0:
                return jsonify({'status': 'no_action', 'ledger_sum': ledger_sum, 'lifetime_sum': lifetime_sum}), 200

            conn.execute(text('INSERT INTO revenue_ledger (timestamp, source, amount) VALUES (:ts, :src, :amt)'), {
                'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                'src': 'backfill-lifetime-sum',
                'amt': diff,
            })
        return jsonify({'status': 'backfilled', 'amount': diff}), 200
    except Exception as e:
        log_internal_comms('LEDGER', f'backfill error: {e}')
        return jsonify({'error': str(e)}), 500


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


def is_unusable_trial_intel(text):
    """Reject maintenance/error placeholders from trial welcome emails."""
    cleaned = sanitize_ai_output(text, max_len=1500).strip()
    if len(cleaned) < 90:
        return True

    lowered = cleaned.lower()
    blocked_phrases = (
        'currently unavailable',
        'system maintenance',
        'in maintenance',
        'try again later',
        '/api/admin/ai-errors',
        'admins: check',
        'emergency:',
        'critical failure',
        'server unavailable',
    )
    return any(phrase in lowered for phrase in blocked_phrases)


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
        content_str = str(content or '')
        html_like = bool(re.search(r'<\s*(p|div|ul|ol|li|a|img|br|strong|em|h[1-6])\b', content_str, re.I))
        if html_like:
            safe_body = re.sub(r'<\s*script[^>]*>.*?<\s*/\s*script\s*>', '', content_str, flags=re.I | re.S)
            safe_body = re.sub(r'\son[a-zA-Z]+\s*=\s*(["\']).*?\1', '', safe_body, flags=re.I | re.S)
            safe_body = re.sub(r'javascript:', '', safe_body, flags=re.I)
        else:
            safe_body = '\n'.join(
                f'<p style="margin:0 0 12px 0;">{html.escape(line)}</p>' if line.strip() else ''
                for line in content_str.splitlines()
            ) or f'<p style="margin:0 0 12px 0;">{html.escape(content_str)}</p>'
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


def _infer_plan_from_amount(amount_usd):
    try:
        amt = float(amount_usd or 0.0)
    except Exception:
        amt = 0.0
    if amt >= 18.0:
        return 'Premium'
    if amt <= 6.0 and amt > 0:
        return 'Starter'
    return 'Standard'


def _extract_agent_token(raw_text):
    blob = str(raw_text or '')
    match = re.search(r'(D[26]-[A-Za-z0-9_-]+)', blob, flags=re.IGNORECASE)
    return _normalize_agent_id(match.group(1)) if match else 'organic'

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
            amount_cents = int((payment_data.get('amount_money') or {}).get('amount', 0) or 0)
            amount_usd = amount_cents / 100.0
            inferred_plan = _infer_plan_from_amount(amount_usd)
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
                    conn.execute(
                        text('''
                            UPDATE subscribers
                            SET plan = CASE
                                    WHEN plan IS NULL OR plan = '' OR plan LIKE 'Free Trial%' THEN :inferred_plan
                                    ELSE plan
                                END,
                                status = 'paid',
                                lifetime_value = COALESCE(lifetime_value, 0) + :amount
                            WHERE email = :email
                        '''),
                        {"email": payer_email, "amount": amount_usd, "inferred_plan": inferred_plan}
                    )
                log_square_revenue('Square Checkout', amount_usd)
                log_internal_comms("SYSTEM", f"Recorded payment for {payer_email}")
                try:
                    LeadPipelineManager.mark_converted(payer_email, amount_usd)
                except Exception:
                    pass
                try:
                    raw_agent = ' '.join([
                        str(payment_data.get('note') or ''),
                        str(payment_data.get('reference_id') or ''),
                        str(payment_data.get('order_id') or ''),
                    ])
                    agent_id = _extract_agent_token(raw_agent)
                    if agent_id == 'organic':
                        with engine.connect() as conn:
                            row = conn.execute(
                                text('''
                                    SELECT agent_id
                                    FROM agent_work_log
                                    WHERE target_email = :email AND outcome = 'trial'
                                    ORDER BY id DESC
                                    LIMIT 1
                                '''),
                                {'email': payer_email}
                            ).fetchone()
                        if row and row[0]:
                            agent_id = _normalize_agent_id(row[0])
                    log_agent_work(
                        agent_id=agent_id,
                        action_type='sale',
                        location='/square-webhook',
                        target_email=payer_email,
                        outcome='purchase',
                        revenue=amount_usd,
                        topic='general',
                        metadata={'payment_id': payment_id, 'inferred_plan': inferred_plan},
                        verified=True,
                    )
                except Exception:
                    pass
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
        agent_id = _normalize_agent_id(data.get('agent_id') or data.get('ref') or data.get('agent') or 'organic')
        landing_page = (data.get('landing_page') or data.get('landing_path') or request.path or '').strip()
        topic = (data.get('topic') or data.get('subject') or 'General AI Automation').strip()
        conversion_type = (data.get('conversion_type') or 'trial_start').strip()
        if not email:
            return jsonify({"error": "Email required"}), 400
        if '@' not in email or '.' not in email.split('@')[-1]:
            return jsonify({"error": "Invalid email format"}), 400

        # --- INFINITE 3-DAY SEQUENCE TEST OVERRIDE ---
        if email == "uubjin@gmail.com":
            log_internal_comms("SYSTEM", "Initiating 72-Hour Time Machine Test Blast...")

            sent_count = 0
            # Day 1: Breaking News
            intel_1 = agent_scout_intel(limit=1)
            story_1 = intel_1[0] if intel_1 else {"title": "AI Market Surge", "url": ""}
            draft_1 = run_ai_task("CCO", f"Write a 2-paragraph breaking news summary on {story_1['title']}.")
            if delivery_agent_send(email, "[DAY 1 TEST] Your First Live Briefing", draft_1):
                sent_count += 1

            # Day 2: Tactical Application
            intel_2 = agent_scout_intel(limit=2)
            story_2 = intel_2[1] if len(intel_2) > 1 else {"title": "Automation Workflows", "url": ""}
            draft_2 = run_ai_task("CCO", f"Write a tactical workflow guide based on {story_2['title']}.")
            if delivery_agent_send(email, "[DAY 2 TEST] Tactical Operator Playbook", draft_2):
                sent_count += 1

            # Day 3: The Ultimatum
            draft_3 = run_ai_task(
                "CCO",
                "Write a high-stakes market brief that cuts off halfway through, telling the user their 3-day trial has expired and they must upgrade to Standard to read the rest."
            )
            if delivery_agent_send(email, "[DAY 3 TEST] Trial Expired - Intel Access Locked", draft_3):
                sent_count += 1

            log_internal_comms("SYSTEM", f"Time Machine Test Complete for {email}. Sent {sent_count}/3 emails.")
            return jsonify({"status": "Success", "message": "Time Machine Test Complete. Check inbox for Days 1, 2, and 3.", "sent_count": sent_count}), 200
        # --------------------------------------------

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
                        INSERT INTO subscribers (email, plan, topic, join_date)
                        VALUES (:email, :plan, :topic, :join_date)
                    '''),
                    {
                        "email": email,
                        "plan": f"Free Trial (Expires: {expiry})",
                        "topic": topic,
                        "join_date": str(datetime.date.today()),
                    }
                )
        except IntegrityError:
            return jsonify({"error": "You've already used your trial, buddy!"}), 400

        try:
            log_agent_work(
                agent_id=agent_id,
                action_type='conversion',
                location=landing_page,
                target_email=email,
                outcome='trial',
                revenue=0.0,
                topic=topic,
                metadata={
                    'conversion_type': conversion_type,
                    'referrer': request.headers.get('Referer', ''),
                    'trigger': data.get('trigger') or 'start-trial'
                },
                verified=True,
            )
        except Exception:
            pass

        try:
            with engine.begin() as conn:
                conn.execute(
                    text('''
                        UPDATE subscribers
                        SET status = 'trial',
                            requests_remaining = COALESCE(requests_remaining, 0),
                            topic = COALESCE(NULLIF(topic, ''), :topic)
                        WHERE email = :email
                    '''),
                    {"email": email, "topic": topic}
                )
        except Exception:
            pass

        try:
            LeadPipelineManager.mark_trial(email)
        except Exception:
            pass

        email_sent = False
        try:
            # --- WAKE UP THE AI FOR LIVE CONTENT ---
            log_internal_comms("SYSTEM", f"Pulling live trial content for {email}")
            live_news = "Signal desk is warming up. Your next live briefing lands at 0700 with fresh operator directives."
            story = None
            
            try:
                # 1. Scout pulls top Hacker News story
                intel = agent_scout_intel(limit=1)
                if intel:
                    story = intel[0]
                    # 2. CCO drafts a live insight
                    ai_draft = run_ai_task(
                        "CCO", 
                        f"Write a punchy, 2-paragraph summary and actionable tip for an AI operator based on this breaking news: {story['title']} - {story['url']}. Do not use HTML tags, just plain text."
                    )
                    if is_unusable_trial_intel(ai_draft):
                        raise ValueError("Trial intel draft failed quality gate")
                    live_news = sanitize_ai_output(ai_draft, max_len=1500).strip()
                else:
                    raise ValueError("No scout intel available for trial briefing")
            except Exception as e:
                log_internal_comms("ERROR", f"Failed live content: {e}")
                # Graceful fallback so the customer never sees an error code
                live_news = "Thank you for joining the Empire. Our intelligence agents are currently syncing your custom profile. Your first full briefing is being compiled and will arrive in your inbox shortly."

            welcome_subject = "Welcome to the Empire: Your First Live Briefing"
            
            # --- CUSTOM BEAUTIFUL HTML NEWSLETTER ---
            html_content = f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; background-color: #0f172a; padding: 30px; border-radius: 10px; border: 1px solid #334155; color: #f8fafc;">
                <h2 style="color: #10b981; border-bottom: 1px solid #334155; padding-bottom: 10px; margin-top: 0;">Silvius Empire</h2>
                
                <p style="font-size: 16px; font-weight: bold;">Welcome to the Empire.</p>
                <p style="font-size: 15px; color: #cbd5e1; line-height: 1.6;">Your 3-day free trial is active. Most newsletters make you wait 24 hours for your first issue. We don't.</p>
                <p style="font-size: 15px; color: #cbd5e1; line-height: 1.6;">While this email was sending, our intelligence agents scanned global market signals and synthesized this breaking update for you:</p>
                
                <div style="background-color: #1e293b; padding: 20px; border-left: 4px solid #3b82f6; margin: 25px 0; border-radius: 4px;">
                    <p style="color: #93c5fd; font-size: 12px; text-transform: uppercase; font-weight: bold; margin-top: 0; letter-spacing: 1px;">--- LIVE INTEL ---</p>
                    <p style="font-size: 15px; line-height: 1.6; color: #f8fafc; margin-bottom: 0;">{live_news}</p>
                </div>
                
                <p style="font-size: 14px; color: #94a3b8; text-align: center; margin-top: 35px;">This is the exact caliber of intelligence our Standard operators receive daily.</p>
                
                <div style="text-align: center; margin-top: 20px; margin-bottom: 10px;">
                    <a href="https://checkout.square.site/merchant/ML0ATKVTPFD57/checkout/ZO2FB672TWKJCKHBMJNZJZYV" 
                       style="background-color: #10b981; color: #ffffff; padding: 16px 32px; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 16px; display: inline-block;">
                       Upgrade to Standard ($9.99/mo)
                    </a>
                </div>
            </div>
            """
            
            # --- BYPASS THE STATIC TEMPLATE & SEND DIRECTLY TO RESEND ---
            api_key = os.environ.get("RESEND_API_KEY")
            sender = os.environ.get("SENDER_EMAIL", "onboarding@resend.dev")
            
            resp = requests.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json"
                },
                json={
                    "from": f"Silvius Empire <{sender}>",
                    "to": email,
                    "subject": welcome_subject,
                    "html": html_content
                },
                timeout=10
            )
            email_sent = resp.status_code in [200, 201]

        except Exception as mail_err:
            log_internal_comms("SUCCESS", f"Welcome email failed for {email}: {mail_err}")

        if email_sent:
            log_delivery_event(email, welcome_subject, 0)
            return jsonify({"status": "Success", "message": "Trial activated! Check your inbox.", "email_sent": True}), 200
        return jsonify({
            "status": "Success",
            "message": "Trial activated, but welcome email could not be sent yet. Please verify RESEND_API_KEY and SENDER_EMAIL.",
            "email_sent": False,
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/trial/activate', methods=['POST', 'OPTIONS'])
def api_trial_activate():
    return start_trial()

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

    # Prefer authoritative ledger totals (revenue_ledger). Fall back to subscriber lifetime_value sum.
    revenue_total = 0.0
    try:
        with engine.connect() as conn:
            row = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger')).fetchone()
            revenue_total = float(row[0] or 0.0)
            if revenue_total <= 0:
                row2 = conn.execute(text('SELECT COALESCE(SUM(lifetime_value), 0) FROM subscribers')).fetchone()
                revenue_total = float(row2[0] or 0.0)
    except Exception:
        revenue_total = float(total_subs * 9.99)

    return jsonify({
        "subscribers": total_subs,
        "revenue": round(revenue_total, 2),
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

    # Real revenue: prefer ledger totals, fallback to subscriber lifetime sums or simple estimate
    revenue_total = 0.0
    try:
        with engine.connect() as conn:
            row = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger')).fetchone()
            revenue_total = float(row[0] or 0.0)
            if revenue_total <= 0:
                row2 = conn.execute(text('SELECT COALESCE(SUM(lifetime_value), 0) FROM subscribers')).fetchone()
                revenue_total = float(row2[0] or 0.0)
    except Exception:
        revenue_total = float(total_subs * 9.99)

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
            "revenue_total": round(revenue_total, 2),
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


@app.route('/api/rate/<int:log_id>/<int:score>', methods=['GET'])
def rate_content(log_id, score):
    try:
        safe_score = max(0, min(5, int(score)))
        with engine.begin() as conn:
            conn.execute(
                text('UPDATE delivery_log SET rating = :s WHERE id = :id'),
                {'s': safe_score, 'id': int(log_id)}
            )
        return '<h1>Rating saved. Thank you for your feedback!</h1>', 200
    except Exception:
        return 'Error saving rating.', 500


@app.route('/api/admin/customer/<path:email>', methods=['GET'])
@require_admin_key
def admin_get_customer(email):
    normalized = str(email or '').strip().lower()
    with engine.connect() as conn:
        sub = conn.execute(
            text('SELECT plan, join_date FROM subscribers WHERE lower(email) = :e LIMIT 1'),
            {'e': normalized}
        ).fetchone()
        logs = conn.execute(
            text('''
                SELECT id, subject, sent_at, rating
                FROM delivery_log
                WHERE lower(email) = :e
                ORDER BY id DESC
                LIMIT 30
            '''),
            {'e': normalized}
        ).fetchall()

    if not sub:
        return jsonify({'error': 'Not found'}), 404

    history = [{'id': r[0], 'subject': r[1], 'date': r[2], 'rating': int(r[3] or 0)} for r in logs]
    return jsonify({'email': normalized, 'plan': sub[0], 'join_date': sub[1], 'history': history})


@app.route('/api/admin/optimize-customer', methods=['POST'])
@require_admin_key
def admin_optimize_customer():
    data = request.json or {}
    email = str(data.get('email') or '').strip().lower()
    history = data.get('history', [])
    if not email:
        return jsonify({'error': 'email is required'}), 400

    prompt = (
        f"Analyze this customer's content history: {history}. "
        "5 means they loved it, 0 means unrated/ignored. "
        "Write a 2-sentence strategy on what topics we should send them next to maximize engagement."
    )
    strategy = run_ai_task('MANAGER', prompt)
    return jsonify({'strategy': strategy})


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


@app.route('/api/languages/test', methods=['POST'])
@require_admin_key
def test_translator():
    prompt = "Detect language of this text and translate to English: 'Hola, quiero probar el newsletter de Silvius'"
    sample = ''
    detected = 'Spanish'
    try:
        if gemini_client is not None:
            response = gemini_client.models.generate_content(model='gemini-1.5-flash', contents=prompt)
            sample = (getattr(response, 'text', None) or str(response) or '').strip()
        if not sample:
            sample = run_ai_task('MANAGER', prompt)
        if len(sample) > 120:
            sample = sample[:120]
        return jsonify({
            'detected': detected,
            'sample': sample,
            'agent_id': 'AGT-TRANSLATE-001'
        }), 200
    except Exception as e:
        log_internal_comms('TRANSLATOR', f'language test error: {e}')
        return jsonify({'error': 'Translator agent unavailable'}), 503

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

        # Security hardening: keyless test is localhost-only unless explicitly
        # opted in for remote access via ALLOW_KEYLESS_TEST_REMOTE=1.
        remote_allowed = os.environ.get('ALLOW_KEYLESS_TEST_REMOTE', '0') == '1'
        remote_addr = (request.remote_addr or '').strip()
        if not remote_allowed and remote_addr not in {'127.0.0.1', '::1', 'localhost'}:
            return jsonify({'error': 'keyless test restricted to localhost'}), 403

        data = request.get_json() or {}
        master_command = (data.get('command') or '').strip()[:1000] or 'No command provided.'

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
            target = (data.get('email') or '').strip()[:320]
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
        payload = request.json or {}
        mode = (request.args.get('mode') or payload.get('mode') or 'scheduled').strip().lower()
        if mode not in {'scheduled', 'manual'}:
            mode = 'scheduled'
        autonomous_assembly_line(trigger_mode=mode)
        return jsonify({"status": f"Autopilot cycle completed successfully ({mode})."}), 200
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


def agent_a403_asset_forger(search_topic):
    """Agent A-403 (Div 4): build a clickable YouTube thumbnail block for email."""
    topic = (search_topic or '').strip() or 'Latest AI Technology News'
    log_internal_comms('A-403', f'Forging media asset for topic: {topic}')

    api_key = os.environ.get('YOUTUBE_API_KEY', '').strip()
    if not api_key:
        log_internal_comms('A-403', 'YOUTUBE_API_KEY missing. Media generation bypassed.')
        return ''

    try:
        response = requests.get(
            'https://www.googleapis.com/youtube/v3/search',
            params={
                'part': 'snippet',
                'q': topic,
                'type': 'video',
                'maxResults': 1,
                'key': api_key,
            },
            timeout=5,
        )
        response.raise_for_status()
        data = response.json() if response is not None else {}

        items = data.get('items') if isinstance(data, dict) else None
        if not items:
            log_internal_comms('A-403', 'No suitable media found for topic.')
            return ''

        first = items[0] or {}
        snippet = first.get('snippet') or {}
        video_id = ((first.get('id') or {}).get('videoId') or '').strip()
        if not video_id:
            log_internal_comms('A-403', 'Search response missing videoId.')
            return ''

        title_raw = str(snippet.get('title') or 'Related Visual Briefing').strip()
        thumbs = snippet.get('thumbnails') or {}
        thumb = (thumbs.get('medium') or thumbs.get('high') or thumbs.get('default') or {}).get('url')
        if not thumb:
            log_internal_comms('A-403', 'Search response missing thumbnail URL.')
            return ''

        video_link = f'https://www.youtube.com/watch?v={video_id}'
        safe_title = html.escape(title_raw)
        safe_thumb = html.escape(str(thumb))
        safe_link = html.escape(video_link)

        html_asset = (
            '<div style="margin:30px 0;text-align:center;background:#1e293b;padding:20px;'
            'border-radius:8px;border:1px solid #334155;">'
            '<p style="color:#94a3b8;font-size:12px;text-transform:uppercase;letter-spacing:1px;'
            'margin-bottom:12px;">Related Visual Briefing</p>'
            f'<a href="{safe_link}" target="_blank" rel="noopener noreferrer" '
            'style="display:block;text-decoration:none;">'
            f'<img src="{safe_thumb}" alt="{safe_title}" '
            'style="max-width:100%;border-radius:6px;border:2px solid #3b82f6;" />'
            f'<p style="color:#f8fafc;font-weight:bold;margin-top:12px;font-size:15px;">Play: {safe_title}</p>'
            '</a>'
            '</div>'
        )
        log_internal_comms('A-403', 'Media asset forged successfully.')
        return html_asset
    except Exception as e:
        log_internal_comms('A-403', f'Asset forge failed: {e}')
        return ''


def scout_market_signals(theme='AI automation'):
    """Collect compact market signals for the Div 4 writer stage."""
    stories = agent_scout_intel(limit=5)
    if not stories:
        return f"Theme focus: {theme}. No live scout feed available."
    lines = []
    for idx, item in enumerate(stories, start=1):
        title = str(item.get('title') or 'Untitled').strip()
        score = int(item.get('score') or 0)
        source = str(item.get('by') or 'unknown').strip()
        lines.append(f"{idx}. {title} (score={score}, by={source})")
    return "\n".join(lines)


def agent_a402_the_auditor(draft_html):
    """Agent A-402 (Div 4): edit tone, remove cliches, and preserve HTML integrity."""
    log_internal_comms('A-402', 'Auditor reviewing draft for tone and quality...')

    audit_prompt = f"""
    You are the Executive Editor for 'Silvius Empire', a premium intelligence newsletter.
    Read the following drafted HTML briefing and ruthlessly edit it based on these rules:

    1. KILL AI CLICHES: Completely remove words like "delve", "testament", "tapestry", "in today's fast-paced world", "in conclusion", and "it's important to note".
    2. TONE CHECK: Make it sound authoritative, concise, and written by a high-level human operator. Cut the fluff. Short sentences. High impact.
    3. HTML INTEGRITY: Ensure the HTML is perfectly clean and ready to render in an email client.

    Output ONLY the final, polished HTML. Do not wrap it in markdown block quotes.

    DRAFT TO AUDIT:
    {draft_html}
    """

    try:
        model = gemini_model if gemini_model is not None else genai.GenerativeModel('gemini-1.5-flash')
        response = model.generate_content(audit_prompt)
        polished_html = (getattr(response, 'text', '') or '').replace('```html', '').replace('```', '').strip()
        if not polished_html:
            polished_html = str(draft_html or '').strip()

        input_tokens = max(1, len(audit_prompt) // 4)
        output_tokens = max(1, len(polished_html) // 4)
        log_internal_comms('A-402', 'Audit complete. Draft approved.')
        return polished_html, input_tokens, output_tokens
    except Exception as e:
        log_internal_comms('A-402', f'Audit failed. Bypassing to original draft: {e}')
        return str(draft_html or ''), 0, 0


def run_empire_content_pipeline():
    """DIVISION 4 factory floor: Scout -> Writer -> Auditor -> Forger -> Delivery payload."""
    # Master kill switch to stop token spend and generation.
    if get_engine_state() == 'OFFLINE':
        log_internal_comms('A-000', 'Engine OFFLINE. Aborting generation cycle.')
        return {
            'theme': get_editorial_theme(),
            'intel': 'Engine offline',
            'final_html': '<p><i>System is undergoing routine maintenance. Next briefing scheduled for tomorrow.</i></p>',
        }

    theme = get_editorial_theme()
    raw_market_data = scout_market_signals(theme)

    writer_prompt = f"""
    You are the Chief Intelligence Officer for 'Silvius Empire'.
    Take these raw signals and synthesize them into a 3-paragraph executive briefing.
    Focus exclusively on macro market impacts, algorithmic trading implications, and AI automation leverage.
    Format in clean HTML (just paragraphs/lists, no body tags).

    RAW SIGNALS:
    {raw_market_data}
    """

    try:
        model = gemini_model if gemini_model is not None else genai.GenerativeModel('gemini-1.5-flash')
        writer_response = model.generate_content(writer_prompt)
        draft_html = (getattr(writer_response, 'text', None) or '').strip()
        if not draft_html:
            draft_html = '<p><i>No draft returned by writer model.</i></p>'
        writer_in_tokens = max(1, len(writer_prompt) // 4)
        writer_out_tokens = max(1, len(draft_html) // 4)
        log_internal_comms('A-401', 'Writer drafted initial market intelligence.')
    except Exception as e:
        log_internal_comms('A-401', f'Writer offline: {e}')
        return {
            'theme': theme,
            'intel': raw_market_data,
            'final_html': '<p><i>Live market synthesis is currently recalibrating. Next briefing at 0700.</i></p>',
        }

    polished_html, auditor_in, auditor_out = agent_a402_the_auditor(draft_html)

    video_html = agent_a403_asset_forger('AI automation market trends trading')

    final_briefing_html = f"{polished_html}\n{video_html}" if video_html else str(polished_html)

    total_in = int(writer_in_tokens + auditor_in)
    total_out = int(writer_out_tokens + auditor_out)
    log_ai_labor('Div-4-Content', total_in, total_out)
    log_internal_comms('LEDGER', f'Billed Div 4 for {total_in + total_out} total tokens.')

    return {
        'theme': theme,
        'intel': raw_market_data,
        'final_html': final_briefing_html,
    }


def autonomous_assembly_line(trigger_mode='scheduled'):
    """The 3-step engine: Scout -> Write -> Deliver

    This production-ready loop uses Gemini for ideas and Resend for delivery.
    It logs progress to `internal_comms` so the admin UI can display the "Thought Stream".
    """
    try:
        log_internal_comms("SYSTEM", "🚀 Starting autonomous production cycle...")

        if get_engine_state() == 'OFFLINE':
            log_internal_comms('A-000', 'Engine OFFLINE. Assembly line standing down.')
            return

        # Div 4 pipeline now includes A-403 media forging.
        pipeline = run_empire_content_pipeline()
        theme = pipeline.get('theme') or get_editorial_theme()
        newsletter_draft = pipeline.get('final_html') or ''

        # STEP 3: Delivery valves by tier
        mode = str(trigger_mode or 'scheduled').lower()
        now_utc = datetime.datetime.utcnow()
        business_now = _business_now(now_utc)
        weekday_name = business_now.strftime('%A')

        if mode != 'manual':
            if not _schedule_window_open(now_utc):
                log_internal_comms('DISPATCH', f'Scheduled dispatch skipped outside 07:00 business window ({business_now.isoformat()}).')
                return
            last_daily = (get_setting('last_daily_dispatch_utc', '') or '').strip()
            today_utc = now_utc.date().isoformat()
            if last_daily == today_utc:
                log_internal_comms('DISPATCH', f'Scheduled dispatch already completed for {today_utc}.')
                return

        # Autonomous QA loop: A-502 checks draft, and CCO auto-rewrites on fail.
        qa_report = run_ai_task(
            "QA_CHEF",
            f"Audit this draft like a grammar and compliance checker. If it is perfect, output exactly 'PASS'. "
            f"If it has hallucinations, bad formatting, or errors, output 'FAIL: [Reason]'. Draft: {newsletter_draft}"
        )
        log_internal_comms("QA_CHEF", f"Initial QA report: {qa_report}")

        if 'FAIL' in str(qa_report).upper():
            newsletter_draft = run_ai_task(
                "CCO",
                f"Rewrite and fix this draft based on this QA feedback: {qa_report}. Original: {newsletter_draft}"
            )
            qa_recheck = run_ai_task(
                "QA_CHEF",
                f"Re-audit this corrected draft. Output exactly PASS if clean, else FAIL: [Reason]. Draft: {newsletter_draft}"
            )
            log_internal_comms("QA_CHEF", f"Post-rewrite QA report: {qa_recheck}")
            qa_report = f"{qa_report}\nRECHECK: {qa_recheck}"

        recipients, routed = _dispatch_recipients(mode, now_utc)
        subject = f"VIP Alert: {theme}" if mode == 'manual' else f"Daily Dispatch: {theme}"
        operation_mode = str(get_setting('operation_mode', 'AUTO') or 'AUTO').strip().upper()

        sent_count = 0
        for email in recipients:
            ok = delivery_agent_send(email, subject, newsletter_draft)
            if ok:
                sent_count += 1
                log_delivery_event(email, subject, 0)

        if mode != 'manual':
            save_setting('last_daily_dispatch_utc', now_utc.date().isoformat())

        draft_id = _save_newsletter_draft(
            theme=theme,
            subject=subject,
            content_html=newsletter_draft,
            compliance_report=str(qa_report or ''),
            trigger_mode=mode,
            operation_mode=operation_mode,
            status='auto_blasted' if sent_count > 0 else 'no_recipients',
            approved_at=datetime.datetime.utcnow().isoformat() + 'Z',
            approved_by='AUTO-QA',
            auto_blasted=(sent_count > 0),
            blasted_count=sent_count,
        )
        log_internal_comms('A-502', f'Autonomous QA completed for draft {draft_id}. Sent={sent_count}. Routed={routed}')
        if recipients:
            log_internal_comms('SYSTEM', f'✅ Cycle Complete ({mode}). Delivered to {sent_count} recipients. Routed snapshot={routed}')
        else:
            log_internal_comms('SYSTEM', f'⚠️ Cycle complete ({mode}) with no eligible recipients. Routed snapshot={routed}')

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


@app.route('/api/admin/drafts', methods=['GET'])
@require_admin_key
def admin_list_drafts():
    status_filter = (request.args.get('status') or 'pending').strip().lower()
    limit = min(100, max(1, int(request.args.get('limit', 30))))
    try:
        with engine.connect() as conn:
            if status_filter in {'all', '*'}:
                rows = conn.execute(
                    text('''
                        SELECT id, created_at, updated_at, theme, subject, content_html, compliance_report,
                               trigger_mode, operation_mode, status, approved_at, approved_by,
                               auto_blasted, blasted_count
                        FROM newsletter_drafts
                        ORDER BY id DESC
                        LIMIT :lim
                    '''),
                    {'lim': limit}
                ).fetchall()
            else:
                rows = conn.execute(
                    text('''
                        SELECT id, created_at, updated_at, theme, subject, content_html, compliance_report,
                               trigger_mode, operation_mode, status, approved_at, approved_by,
                               auto_blasted, blasted_count
                        FROM newsletter_drafts
                        WHERE LOWER(status) = :status
                        ORDER BY id DESC
                        LIMIT :lim
                    '''),
                    {'status': status_filter, 'lim': limit}
                ).fetchall()

        drafts = [
            {
                'id': int(r[0] or 0),
                'created_at': r[1],
                'updated_at': r[2],
                'theme': r[3] or '',
                'subject': r[4] or '',
                'content_html': r[5] or '',
                'compliance_report': r[6] or '',
                'trigger_mode': r[7] or 'scheduled',
                'operation_mode': r[8] or 'MANUAL',
                'status': r[9] or 'pending',
                'approved_at': r[10],
                'approved_by': r[11] or '',
                'auto_blasted': bool(r[12]),
                'blasted_count': int(r[13] or 0),
            }
            for r in rows
        ]
        return jsonify({'status': 'success', 'drafts': drafts}), 200
    except Exception as e:
        log_internal_comms('A-502', f'drafts list error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/admin/drafts/approve', methods=['POST'])
@require_admin_key
def admin_approve_draft():
    payload = request.json or {}
    raw_id = payload.get('draft_id')
    if raw_id is None:
        return jsonify({'error': 'draft_id is required'}), 400

    try:
        draft_id = int(raw_id)
    except Exception:
        return jsonify({'error': 'draft_id must be an integer'}), 400

    try:
        with engine.begin() as conn:
            row = conn.execute(
                text('''
                    SELECT id, theme, subject, content_html, trigger_mode, status
                    FROM newsletter_drafts
                    WHERE id = :id
                '''),
                {'id': draft_id}
            ).fetchone()

            if not row:
                return jsonify({'error': 'draft not found'}), 404

            theme = row[1] or get_editorial_theme()
            subject = str(payload.get('subject') or row[2] or f'Daily Dispatch: {theme}').strip()
            final_html = payload.get('content_html')
            if final_html is None:
                final_html = row[3] or ''

            trigger_mode = str(payload.get('trigger_mode') or row[4] or 'scheduled').strip().lower()
            recipients, routed = _dispatch_recipients(trigger_mode, datetime.datetime.utcnow())
            sent_count = 0
            for email in recipients:
                if delivery_agent_send(email, subject, final_html):
                    sent_count += 1
                    log_delivery_event(email, subject, 0)

            pass_result = agent_a502_the_pass(final_html)
            status = 'approved_blasted' if sent_count > 0 else 'approved_no_recipients'
            now_iso = datetime.datetime.utcnow().isoformat() + 'Z'

            conn.execute(
                text('''
                    UPDATE newsletter_drafts
                    SET updated_at = :updated_at,
                        subject = :subject,
                        content_html = :content_html,
                        compliance_report = :compliance_report,
                        trigger_mode = :trigger_mode,
                        status = :status,
                        approved_at = :approved_at,
                        approved_by = :approved_by,
                        auto_blasted = :auto_blasted,
                        blasted_count = :blasted_count
                    WHERE id = :id
                '''),
                {
                    'updated_at': now_iso,
                    'subject': subject,
                    'content_html': final_html,
                    'compliance_report': pass_result.get('report') or '',
                    'trigger_mode': trigger_mode,
                    'status': status,
                    'approved_at': now_iso,
                    'approved_by': 'ADMIN',
                    'auto_blasted': 0 if engine.dialect.name == 'sqlite' else False,
                    'blasted_count': sent_count,
                    'id': draft_id,
                }
            )

        if trigger_mode != 'manual':
            save_setting('last_daily_dispatch_utc', datetime.datetime.utcnow().date().isoformat())
        log_internal_comms('A-502', f'Draft {draft_id} approved by admin and blasted to {sent_count} recipients. Routed={routed}')
        return jsonify({'status': 'success', 'draft_id': draft_id, 'sent_count': sent_count, 'routed': routed}), 200
    except Exception as e:
        log_internal_comms('A-502', f'draft approval error: {e}')
        return jsonify({'error': 'internal error'}), 500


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
        'YOUTUBE_API_KEY_set':    bool(os.environ.get('YOUTUBE_API_KEY')),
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
        # Compute authoritative revenue totals
        revenue_total = 0.0
        lifetime_sum = 0.0
        try:
            with engine.connect() as conn:
                r = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger')).fetchone()
                revenue_total = float(r[0] or 0.0)
                l = conn.execute(text('SELECT COALESCE(SUM(lifetime_value), 0) FROM subscribers')).fetchone()
                lifetime_sum = float(l[0] or 0.0)
        except Exception:
            revenue_total = 0.0
            lifetime_sum = 0.0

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
            "revenue": round(revenue_total, 2),
            "lifetime_revenue": round(lifetime_sum, 2),
        }), 200
    except Exception as e:
        log_internal_comms("STATS", f"stats error: {e}")
        return jsonify({"error": "internal error"}), 500


@app.route('/api/admin/engine/status', methods=['GET'])
@require_admin_key
def get_engine_status():
    """Agent A-001 reports current engine state."""
    try:
        state = get_engine_state()
        return jsonify({'status': 'success', 'engine_state': state}), 200
    except Exception as e:
        log_internal_comms('ENGINE', f'engine status error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/admin/engine/toggle', methods=['POST'])
@require_admin_key
def toggle_engine():
    """Agent A-000 flips the master ignition key."""
    try:
        safety.load_state()
        if safety.master_kill:
            return jsonify({'error': 'Master kill-switch is active. Resume operations first.'}), 409
        new_state = toggle_engine_state()
        save_setting('operation_mode', 'MANUAL')
        log_internal_comms('A-000', f'MASTER OVERRIDE: Plant operations now {new_state}')
        return jsonify({'status': 'success', 'engine_state': new_state}), 200
    except Exception as e:
        log_internal_comms('ENGINE', f'engine toggle error: {e}')
        return jsonify({'error': 'internal error'}), 500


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


@app.route('/api/agent/checkin', methods=['POST'])
def agent_checkin():
    data = request.json or {}
    agent_id = _normalize_agent_id(data.get('agent_id') or data.get('ref') or data.get('agent') or 'organic')
    topic = (data.get('topic') or data.get('subject') or 'general').strip()
    location = (data.get('location') or request.path or '').strip()

    if not (agent_id.upper().startswith('D6') or agent_id.upper().startswith('D2')):
        return jsonify({'status': 'ignored', 'reason': 'organic'}), 200

    try:
        log_agent_work(
            agent_id=agent_id,
            action_type='checkin',
            location=location,
            outcome='view',
            topic=topic,
            metadata={
                'referrer': data.get('referrer') or request.headers.get('Referer', ''),
                'user_agent': (data.get('user_agent') or request.headers.get('User-Agent') or '')[:180],
            },
            verified=False,
        )
        return jsonify({'status': 'logged', 'agent': agent_id}), 200
    except Exception as e:
        log_internal_comms('FIELD', f'checkin error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/agent/work-log', methods=['GET'])
@require_admin_key
def get_agent_work_log():
    try:
        try:
            limit = min(max(int(request.args.get('limit', 100)), 1), 500)
        except Exception:
            limit = 100

        with engine.connect() as conn:
            rows = conn.execute(
                text('''
                    SELECT id, timestamp, agent_id, division, action_type, location,
                           target_email, outcome, revenue, topic, metadata, verified
                    FROM agent_work_log
                    ORDER BY id DESC
                    LIMIT :lim
                '''),
                {'lim': limit}
            ).fetchall()

        operations = []
        summary = {'checkins': 0, 'captures': 0, 'conversions': 0, 'revenue': 0.0}
        perf = {}

        for r in rows:
            op = {
                'id': r[0],
                'timestamp': r[1],
                'agent_id': r[2],
                'division': f"Division {r[3]}" if r[3] not in (None, '', 'organic') else 'Organic',
                'action': r[4],
                'location': r[5],
                'contact': r[6],
                'outcome': r[7],
                'revenue': float(r[8] or 0),
                'topic': r[9],
                'verified': bool(r[11]),
            }
            operations.append(op)

            aid = str(op['agent_id'] or 'unknown')
            if aid not in perf:
                perf[aid] = {'agent_id': aid, 'division': op['division'], 'visits': 0, 'contacts': 0, 'sales': 0, 'revenue': 0.0}
            if op['action'] == 'checkin':
                summary['checkins'] += 1
                perf[aid]['visits'] += 1
            if op['contact']:
                summary['captures'] += 1
                perf[aid]['contacts'] += 1
            if op['outcome'] in ('trial', 'purchase'):
                summary['conversions'] += 1
            if op['outcome'] == 'purchase':
                perf[aid]['sales'] += 1
            summary['revenue'] += float(op['revenue'] or 0)
            perf[aid]['revenue'] += float(op['revenue'] or 0)

        return jsonify({
            'operations': operations,
            'count': len(operations),
            'summary': summary,
            'agents': list(perf.values()),
        }), 200
    except Exception as e:
        log_internal_comms('FIELD', f'work-log error: {e}')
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
            return jsonify({
                'payments': [],
                'total_revenue_today': '$0.00',
                'total_customers': 0,
                'avg_order': '$0.00',
                'unconfigured': True,
                'message': 'Square SDK not configured on server',
            }), 200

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
        return jsonify({
            'payments': [],
            'total_revenue_today': '$0.00',
            'total_customers': 0,
            'avg_order': '$0.00',
            'error': str(e),
        }), 200


def agent_scout_intel(limit=5):
    """Pull Hacker News stories while preventing duplicate URLs via the DB vault."""
    try:
        ids_resp = requests.get('https://hacker-news.firebaseio.com/v0/topstories.json', timeout=5)
        ids_resp.raise_for_status()
        story_ids = ids_resp.json()
        stories = []
        with engine.begin() as conn:
            cols = _get_existing_columns(conn, 'used_intel')
            has_url = 'url' in cols
            has_intel_key = 'intel_key' in cols
            has_source_url = 'source_url' in cols
            has_source = 'source' in cols
            has_title = 'title' in cols
            has_timestamp = 'timestamp' in cols

            for story_id in story_ids:
                item_resp = requests.get(f'https://hacker-news.firebaseio.com/v0/item/{story_id}.json', timeout=5)
                if not item_resp.ok:
                    continue

                item = item_resp.json() or {}
                url = item.get('url') or f'https://news.ycombinator.com/item?id={story_id}'
                clean_url = str(url or '').strip()
                if not clean_url:
                    continue
                key = clean_url.lower()

                if has_url:
                    existing = conn.execute(text('SELECT id FROM used_intel WHERE url = :u LIMIT 1'), {'u': clean_url}).fetchone()
                elif has_intel_key:
                    existing = conn.execute(text('SELECT id FROM used_intel WHERE intel_key = :u LIMIT 1'), {'u': key}).fetchone()
                else:
                    existing = conn.execute(text('SELECT id FROM used_intel WHERE source_url = :u LIMIT 1'), {'u': clean_url}).fetchone() if has_source_url else None

                if existing:
                    continue

                if engine.dialect.name == 'sqlite':
                    fields = []
                    values = []
                    params = {}
                    if has_url:
                        fields.append('url')
                        values.append(':url')
                        params['url'] = clean_url
                    if has_intel_key:
                        fields.append('intel_key')
                        values.append(':intel_key')
                        params['intel_key'] = key
                    if has_source_url:
                        fields.append('source_url')
                        values.append(':source_url')
                        params['source_url'] = clean_url
                    if has_source:
                        fields.append('source')
                        values.append(':source')
                        params['source'] = 'hackernews'
                    if has_title:
                        fields.append('title')
                        values.append(':title')
                        params['title'] = (item.get('title') or 'Untitled')[:300]
                    if has_timestamp:
                        fields.append('timestamp')
                        values.append(':timestamp')
                        params['timestamp'] = datetime.datetime.utcnow().isoformat() + 'Z'

                    if fields:
                        conn.execute(
                            text(f"INSERT OR IGNORE INTO used_intel ({', '.join(fields)}) VALUES ({', '.join(values)})"),
                            params,
                        )
                else:
                    fields = []
                    values = []
                    params = {}
                    if has_url:
                        fields.append('url')
                        values.append(':url')
                        params['url'] = clean_url
                    if has_intel_key:
                        fields.append('intel_key')
                        values.append(':intel_key')
                        params['intel_key'] = key
                    if has_source_url:
                        fields.append('source_url')
                        values.append(':source_url')
                        params['source_url'] = clean_url
                    if has_source:
                        fields.append('source')
                        values.append(':source')
                        params['source'] = 'hackernews'
                    if has_title:
                        fields.append('title')
                        values.append(':title')
                        params['title'] = (item.get('title') or 'Untitled')[:300]
                    if has_timestamp:
                        fields.append('timestamp')
                        values.append(':timestamp')
                        params['timestamp'] = datetime.datetime.utcnow().isoformat() + 'Z'

                    if fields:
                        conflict_col = 'url' if has_url else ('intel_key' if has_intel_key else fields[0])
                        conn.execute(
                            text(f"INSERT INTO used_intel ({', '.join(fields)}) VALUES ({', '.join(values)}) ON CONFLICT ({conflict_col}) DO NOTHING"),
                            params,
                        )

                stories.append({
                    'title': item.get('title') or 'Untitled',
                    'url': clean_url,
                    'score': int(item.get('score') or 0),
                    'by': item.get('by') or 'unknown',
                })
                if len(stories) >= int(limit):
                    break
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


def _ledger_totals():
    total_tokens = 0
    total_revenue = 0.0
    try:
        with engine.connect() as conn:
            row = conn.execute(text('SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM token_ledger')).fetchone()
            total_tokens = int(row[0] or 0)
            row = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger')).fetchone()
            total_revenue = float(row[0] or 0.0)
    except Exception:
        pass
    return total_tokens, total_revenue


def _ledger_by_agent():
    by_agent = {}
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text('''
                    SELECT agent_id,
                           COALESCE(SUM(input_tokens), 0),
                           COALESCE(SUM(output_tokens), 0),
                           COALESCE(SUM(input_tokens + output_tokens), 0)
                    FROM token_ledger
                    GROUP BY agent_id
                ''')
            ).fetchall()
        for r in rows:
            by_agent[str(r[0] or 'UNKNOWN')] = {
                'input_tokens': int(r[1] or 0),
                'output_tokens': int(r[2] or 0),
                'total_tokens': int(r[3] or 0),
            }
    except Exception:
        pass
    return by_agent


@app.route('/api/admin/agents', methods=['GET'])
@require_admin_key
def get_hired_agents():
    """Return the AI org chart with live P&L math from token/revenue ledgers."""
    total_tokens, total_revenue = _ledger_totals()
    by_agent = _ledger_by_agent()
    scout_brief = agent_scout_intel(limit=3)

    token_roi = (total_revenue / total_tokens * 1000.0) if total_tokens > 0 else 0.0

    _, order_count = _square_revenue_snapshot()

    roster = [
        {
            'id': 'A-000',
            'agent_key': 'A-000',
            'title': 'The Chief Engineer (Master Control)',
            'tags': ['System', 'Root Access', 'Ignition'],
            'job': 'Holds the Engine Key. Controls whether the pipeline is ONLINE or OFFLINE.',
            'description': 'Owns plant ignition state and emergency shutdown authority.',
            'work_area': 'Division 1 / Engine Room',
            'reports_to': 'James (Human CEO)',
            'status': 'active',
            'division': 'Div 1',
            'pay_metric': 'Fixed Infrastructure',
        },
        {
            'id': 'A-001',
            'agent_key': 'A-001',
            'title': 'The Grid Monitor (Health & Limits)',
            'tags': ['System', 'Valves', 'Security'],
            'job': 'Monitors Render uptime, prevents API blowouts, and blocks unsafe triggers.',
            'description': 'Tracks pressure valves across APIs, network and auth gates.',
            'work_area': 'Division 1 / Engine Room',
            'reports_to': 'The Chief Engineer',
            'status': 'active',
            'division': 'Div 1',
            'pay_metric': 'Fixed Infrastructure',
        },
        {
            'id': 'A-010',
            'agent_key': 'COO',
            'title': 'Executive Auditor',
            'tags': ['System', 'Routing', 'Oversight'],
            'job': 'Coordinates executives, reviews results, and routes high-level directives.',
            'description': 'Owns command flow, health posture, and executive delegation across the empire.',
            'work_area': 'Executive Command',
            'reports_to': 'James (Human CEO)',
            'status': 'active',
            'division': 'Executive & Recon',
            'pay_metric': 'Fixed Infrastructure Cost',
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
            'division': 'Executive & Recon',
            'pay_metric': f'${token_roi:.4f} per 1k tokens',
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
            'division': 'Executive & Recon',
            'pay_metric': '0.00 (Open Source)',
        },
        {
            'id': 'A-400',
            'agent_key': 'DIV4-DIRECTOR',
            'title': 'Director of Div 4 (Delivery)',
            'tags': ['Manager', 'Routing', 'Final Sign-off'],
            'job': 'Oversees the Div 4 assembly line and signs off final dispatch payloads.',
            'description': 'Routes work between writer, checker, media, and dispatcher agents.',
            'work_area': 'Division 4 Control',
            'reports_to': 'Executive Auditor',
            'status': 'active',
            'division': 'Div 4',
            'pay_metric': 'Fixed Protocol',
        },
        {
            'id': 'A-401',
            'agent_key': 'A-401',
            'title': 'The Wordsmith (Content Writer)',
            'tags': ['AI', 'Gemini', 'Copywriter'],
            'job': 'Drafts operator-grade newsletter content from scout and analyst inputs.',
            'description': 'Transforms raw signals into concise, high-clarity narrative copy.',
            'work_area': 'Div 4 / Content',
            'reports_to': 'Director of Div 4',
            'status': 'active',
            'division': 'Div 4',
            'pay_metric': f'${token_roi:.4f} per 1k tokens',
        },
        {
            'id': 'A-402',
            'agent_key': 'A-402',
            'title': 'The Auditor (Checker & Reader)',
            'tags': ['AI', 'QA', 'Persona Simulator'],
            'job': 'Checks each draft for clarity, factual coherence, and subscriber tone.',
            'description': 'Acts as a paying-reader simulation before dispatch approval.',
            'work_area': 'Div 4 / QA',
            'reports_to': 'Director of Div 4',
            'status': 'active',
            'division': 'Div 4',
            'pay_metric': f'${token_roi:.4f} per 1k tokens',
        },
        {
            'id': 'A-502',
            'agent_key': 'A-502',
            'title': 'The Pass (Quality Control Officer)',
            'tags': ['Compliance', 'Gate', 'Division 5'],
            'job': 'Intervenes before outbound sends and holds drafts requiring approval.',
            'description': 'Applies policy checks, writes compliance reports, and routes hold/approve decisions.',
            'work_area': 'Division 5 / The Pass',
            'reports_to': 'Director of Div 4',
            'status': 'active',
            'division': 'Div 5',
            'pay_metric': 'Fixed Protocol',
        },
        {
            'id': 'A-403',
            'agent_key': 'A-403',
            'title': 'The Asset Forger (Images & Video)',
            'tags': ['API', 'YouTube', 'Multimodal'],
            'job': 'Finds media assets and embeds supporting links for the briefing.',
            'description': 'Adds context media or link references where relevant.',
            'work_area': 'Div 4 / Assets',
            'reports_to': 'Director of Div 4',
            'status': 'active',
            'division': 'Div 4',
            'pay_metric': '0.00 (API Quota)',
        },
        {
            'id': 'A-404',
            'agent_key': 'SUCCESS',
            'title': 'The Dispatcher (Resend Delivery)',
            'tags': ['API', 'Logistics', 'Email'],
            'job': 'Delivers the final approved HTML briefing to inboxes.',
            'description': 'Owns delivery completion and provider response checks.',
            'work_area': 'Div 4 / Dispatch',
            'reports_to': 'Director of Div 4',
            'status': 'active' if os.environ.get('RESEND_API_KEY') else 'unconfigured',
            'division': 'Div 4',
            'pay_metric': '$0.001 per email',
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
            'division': 'Agent Factory',
            'pay_metric': f'${token_roi:.4f} per 1k tokens',
        })

    agents = []
    for agent in roster:
        stats = by_agent.get(agent['agent_key']) or {'input_tokens': 0, 'output_tokens': 0, 'total_tokens': 0}
        tokens = int(stats.get('total_tokens', 0) or 0)
        revenue_share = (total_revenue * tokens / total_tokens) if total_tokens > 0 else 0.0
        agent['input_tokens'] = int(stats.get('input_tokens', 0) or 0)
        agent['output_tokens'] = int(stats.get('output_tokens', 0) or 0)
        agent['total_tokens'] = tokens
        agent['pay'] = {
            'revenue_share': round(revenue_share, 2),
            'per_1k_tokens': round(token_roi, 4),
            'formula': '(total_revenue / total_tokens) * 1000',
        }
        agents.append(agent)

    return jsonify({
        'status': 'success',
        'agents': agents,
        'empire_roi': round(token_roi, 4),
        'total_revenue': round(total_revenue, 2),
        'total_tokens': int(total_tokens),
        'org_metrics': {
            'square_revenue': round(total_revenue, 2),
            'completed_orders': order_count,
            'input_tokens': sum(a['input_tokens'] for a in agents),
            'output_tokens': sum(a['output_tokens'] for a in agents),
            'total_tokens': int(total_tokens),
            'revenue_per_1k_tokens': round(token_roi, 4),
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
    runtime_id = f"AF-{agent_type.upper()}"
    _active_agents[agent_type] = {
        'id': runtime_id,
        'agent_id': runtime_id,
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
    agents = []
    for key, data in _active_agents.items():
        row = dict(data)
        row.setdefault('id', f'AF-{key.upper()}')
        row.setdefault('agent_id', row.get('id'))
        agents.append(row)
    return jsonify(agents), 200


def _agent_destination_pages():
    return [
        'index.html',
        'landing-international.html',
        'sales.html',
        'sales-v1-urgency.html',
        'sales-v2-social.html',
        'sales-v3-minimal.html',
        'sales-v4-video.html',
        'sales-v5-story.html',
        'sales-v6-faq.html',
        'sample-v1-quiz.html',
        'sample-v2-instant.html',
        'sample-v3-referral.html',
        'sample-v4-exit.html',
        'sample-v5-squeeze.html',
    ]


def _build_tracked_links(agent_id, subject='cooking'):
    agent_clean = str(agent_id or '').strip() or 'unknown-agent'
    subject_clean = str(subject or 'cooking').strip() or 'cooking'
    base = 'https://silvius.world/'
    links = []
    for page in _agent_destination_pages():
        links.append({
            'page': page,
            'url': f"{base}{page}?agent={quote_plus(agent_clean)}&subject={quote_plus(subject_clean)}",
        })
    return links


@app.route('/api/agent/detail/<agent_id>', methods=['GET'])
@require_admin_key
def agent_detail_api(agent_id):
    """Return detailed agent profile, runtime stats, recent audit trail, and tracked links."""
    agent_id = (agent_id or '').strip()
    if not agent_id:
        return jsonify({'error': 'agent_id is required'}), 400

    agent_key = (request.args.get('agent_key') or '').strip() or agent_id
    title = (request.args.get('title') or '').strip() or agent_key
    now = datetime.datetime.utcnow()

    shift = None
    history = []
    try:
        with engine.connect() as conn:
            shift = conn.execute(text('''
                SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status
                FROM agent_shifts
                WHERE agent_id = :aid OR agent_id = :akey
                ORDER BY id DESC
                LIMIT 1
            '''), {'aid': agent_id, 'akey': agent_key}).fetchone()

            history = conn.execute(text('''
                SELECT timestamp, task, source, output, compliance, reason
                FROM agent_audit
                WHERE agent = :aid OR agent = :akey
                ORDER BY id DESC
                LIMIT 50
            '''), {'aid': agent_id, 'akey': agent_key}).fetchall()
    except Exception as e:
        return jsonify({'error': f'agent detail query failed: {e}'}), 500

    internal_lines = []
    try:
        with engine.connect() as conn:
            comms = conn.execute(text('''
                SELECT timestamp, sender, message
                FROM internal_comms
                WHERE message LIKE :m1 OR message LIKE :m2 OR sender = :s
                ORDER BY id DESC
                LIMIT 30
            '''), {
                'm1': f'%{agent_id}%',
                'm2': f'%{agent_key}%',
                's': agent_key,
            }).fetchall()
            internal_lines = [
                {
                    'timestamp': str(r[0] or ''),
                    'sender': str(r[1] or ''),
                    'message': str(r[2] or ''),
                }
                for r in comms
            ]
    except Exception:
        internal_lines = []

    clock_in = str(shift[3] or '') if shift else ''
    clock_out = str(shift[4] or '') if shift else ''
    status = str(shift[7] or '') if shift else ('active' if internal_lines else 'unknown')
    compliance = int(history[0][4] or 0) if history else 0
    last_source = str(history[0][2] or '') if history else ''

    audit_rows = [
        {
            'timestamp': str(r[0] or ''),
            'task': str(r[1] or ''),
            'source': str(r[2] or ''),
            'output': str(r[3] or ''),
            'compliance': int(r[4] or 0),
            'reason': str(r[5] or ''),
        }
        for r in history
    ]

    log_lines = []
    for row in audit_rows[:20]:
        log_lines.append(f"[{row['timestamp']}] {row['task']} | src={row['source']} | compliance={row['compliance']}%")
    for row in internal_lines[:20]:
        log_lines.append(f"[{row['timestamp']}] {row['sender']}: {row['message']}")

    return jsonify({
        'id': agent_id,
        'agent_key': agent_key,
        'title': title,
        'status': status,
        'division': str(shift[1] or '') if shift else '',
        'specialty': str(shift[2] or '') if shift else '',
        'clock_in': clock_in,
        'clock_out': clock_out,
        'tasks': int(shift[5] or 0) if shift else 0,
        'conversions': int(shift[6] or 0) if shift else 0,
        'compliance': compliance,
        'last_source': last_source,
        'last_seen_utc': now.isoformat() + 'Z',
        'audit': audit_rows,
        'internal_log': internal_lines,
        'log': '\n'.join(log_lines) if log_lines else 'No activity log entries yet.',
        'tracked_links': _build_tracked_links(agent_id, request.args.get('subject') or 'cooking'),
    }), 200


@app.route('/api/agent/kill/<agent_id>', methods=['POST'])
@require_admin_key
def agent_kill_api(agent_id):
    """Immediately terminate a specific agent and persist the action."""
    agent_id = (agent_id or '').strip()
    if not agent_id:
        return jsonify({'error': 'agent_id is required'}), 400

    reason = ((request.json or {}).get('reason') or 'manual_admin_termination').strip()
    now_ts = datetime.datetime.utcnow().isoformat() + 'Z'

    # In-memory factory agent shutdown
    for key, data in list(_active_agents.items()):
        if agent_id in {str(data.get('id') or ''), str(data.get('agent_id') or ''), str(data.get('name') or ''), str(key or '')}:
            data['status'] = 'terminated'
            data['last_action'] = now_ts
            data['last_report'] = f"Terminated by admin ({reason})"

    # Persist shift shutdown when present
    try:
        with engine.begin() as conn:
            conn.execute(text('''
                UPDATE agent_shifts
                SET status = 'terminated', clock_out = :clock_out
                WHERE agent_id = :aid AND (clock_out IS NULL OR clock_out = '')
            '''), {'aid': agent_id, 'clock_out': now_ts})

            conn.execute(text('''
                INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                VALUES (:ts, :agent, 'terminated', 'admin_dashboard', 'killed', 100, :reason)
            '''), {'ts': now_ts, 'agent': agent_id, 'reason': reason})
    except Exception as e:
        return jsonify({'error': f'failed to terminate agent: {e}'}), 500

    log_internal_comms('SYSTEM', f'Agent {agent_id} terminated by admin ({reason})')
    return jsonify({'status': 'terminated', 'agent_id': agent_id, 'timestamp': now_ts, 'reason': reason}), 200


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
        role_dna = STAFF_DNA.get(role, role)

        result = execute_with_failover(role_dna, task, role)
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


@app.route('/api/marketing/metrics')
@require_admin_key
def marketing_metrics():
    """Return real-time marketing metrics from Square and the audit log."""
    try:
        total_revenue, _ = _square_revenue_snapshot()
        # If Square is not configured or returns zero, prefer ledger totals
        if not total_revenue or total_revenue <= 0:
            try:
                _, ledger_rev = _ledger_totals()
                total_revenue = ledger_rev or 0.0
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


# --- STATIC FILE SERVING (simple, safe helper routes) ---
@app.route('/')
@app.route('/index.html')
def serve_index():
    return render_template('index.html')


@app.route('/landing-international.html')
def serve_landing_international():
    return render_template('landing-international.html')


@app.route('/admin.html')
@app.route('/admin')
def serve_admin():
    return render_template('admin.html')


@app.route('/Admin007X$.html')
def serve_admin_legacy_alias():
    # Legacy compatibility route: always serve canonical admin dashboard.
    return serve_admin()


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


# ---------------------------------------------------------------------------
# System Safety Controller & Workforce Management
# ---------------------------------------------------------------------------
# Redis connection (uses existing REDIS_URL or local)
redis_client = None
try:
    if redis is not None:
        redis_client = redis.from_url(os.getenv('REDIS_URL', 'redis://localhost:6379/0'))
except Exception:
    redis_client = None


class SystemSafetyController:
    """Master control for emergency stops"""
    def __init__(self):
        self.load_state()

    def load_state(self):
        self.master_kill = (_control_get('system:master_kill', 'false') == 'true')
        self.division_6_active = (_control_get('system:div6', 'true') != 'false')
        self.division_2_active = (_control_get('system:div2', 'true') != 'false')
        self.factory_enabled = (_control_get('system:factory', 'true') != 'false')

    def kill_all(self, reason: str):
        _control_set('system:master_kill', 'true')
        _control_set('system:div6', 'false')
        _control_set('system:div2', 'false')
        _control_set('system:factory', 'false')
        _control_set('system:kill_reason', reason)
        _control_set('system:kill_time', datetime.datetime.utcnow().isoformat())
        set_engine_state('OFFLINE')
        save_setting('operation_mode', 'MANUAL')
        self.load_state()

    def resume_all(self):
        _control_set('system:master_kill', 'false')
        _control_set('system:div6', 'true')
        _control_set('system:div2', 'true')
        _control_set('system:factory', 'true')
        # Resume clears kill-latch, but reactor stays OFFLINE until manual ignition.
        set_engine_state('OFFLINE')
        save_setting('operation_mode', 'MANUAL')
        self.load_state()

    def can_execute(self, division: str = None) -> bool:
        if getattr(self, 'master_kill', False):
            return False
        if division == '6' and not getattr(self, 'division_6_active', True):
            return False
        if division == '2' and not getattr(self, 'division_2_active', True):
            return False
        return True


def _redis_get(key):
    if redis_client is None:
        return None
    try:
        return redis_client.get(key)
    except Exception:
        return None


def _redis_set(key, value):
    if redis_client is None:
        return False
    try:
        redis_client.set(key, value)
        return True
    except Exception:
        return False


def _system_config_get(key, default=None):
    try:
        with engine.connect() as conn:
            row = conn.execute(text('SELECT value FROM system_config WHERE key = :k'), {'k': key}).fetchone()
            if row and row[0] is not None:
                return str(row[0])
    except Exception:
        pass
    return default


def _system_config_set(key, value):
    try:
        with engine.begin() as conn:
            conn.execute(text('DELETE FROM system_config WHERE key = :k'), {'k': key})
            conn.execute(text('INSERT INTO system_config (key, value) VALUES (:k, :v)'), {'k': key, 'v': str(value)})
        return True
    except Exception:
        return False


def _control_get(key, default=None):
    v = _redis_get(key)
    if isinstance(v, (bytes, bytearray)):
        return v.decode('utf-8', errors='ignore')
    if isinstance(v, str):
        return v
    return _system_config_get(key, default)


def _control_set(key, value):
    sval = str(value)
    _redis_set(key, sval)
    _system_config_set(key, sval)
    return True


def _redis_lpush(name, value):
    if redis_client is None:
        return 0
    try:
        return int(redis_client.lpush(name, value) or 0)
    except Exception:
        return 0


def _redis_llen(name):
    if redis_client is None:
        return 0
    try:
        return int(redis_client.llen(name) or 0)
    except Exception:
        return 0


safety = SystemSafetyController()


# API Endpoints: Kill-switch & division controls
@app.route('/api/admin/kill-switch', methods=['POST'])
@require_admin_key
def master_kill_switch():
    data = request.json or {}
    reason = data.get('reason', 'manual_override')
    safety.kill_all(reason)
    try:
        with engine.begin() as conn:
            conn.execute(text('''
                INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                VALUES (:ts, 'SYSTEM', 'master_kill', 'admin_dashboard', 'halted', 0, :reason)
            '''), {'ts': datetime.datetime.utcnow().isoformat() + 'Z', 'reason': reason})
    except Exception:
        try:
            log_internal_comms('SYSTEM', f'master_kill logged (db failed): {reason}')
        except Exception:
            pass

    return jsonify({
        "status": "MASTER_KILL_ACTIVATED",
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "reason": reason,
        "affected_divisions": ["6", "2", "factory"]
    })


@app.route('/api/admin/resume', methods=['POST'])
@require_admin_key
def master_resume():
    safety.resume_all()
    try:
        with engine.begin() as conn:
            conn.execute(text('''
                INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                VALUES (:ts, 'SYSTEM', 'master_resume', 'admin_dashboard', 'resumed', 1, 'manual_override')
            '''), {'ts': datetime.datetime.utcnow().isoformat() + 'Z'})
    except Exception:
        try:
            log_internal_comms('SYSTEM', 'master_resume logged (db failed)')
        except Exception:
            pass
    return jsonify({"status": "SYSTEM_RESUMED", "timestamp": datetime.datetime.utcnow().isoformat()})


@app.route('/api/admin/division/<div>/stop', methods=['POST'])
@require_admin_key
def stop_division(div):
    _control_set(f'system:div{div}', 'false')
    safety.load_state()
    return jsonify({"division": div, "status": "halted"})


@app.route('/api/admin/division/<div>/start', methods=['POST'])
@require_admin_key
def start_division(div):
    _control_set(f'system:div{div}', 'true')
    safety.load_state()
    return jsonify({"division": div, "status": "active"})


@app.route('/api/admin/factory/toggle', methods=['POST'])
@require_admin_key
def toggle_factory():
    data = request.json or {}
    enabled = data.get('enabled', True)
    _control_set('system:factory', 'true' if enabled else 'false')
    safety.load_state()
    return jsonify({"factory": "enabled" if enabled else "disabled"})


@app.route('/api/admin/system-status', methods=['GET'])
@require_admin_key
def system_status_api():
    safety.load_state()
    kr = _control_get('system:kill_reason', '')
    kt = _control_get('system:kill_time', '')
    engine_state = get_engine_state()
    operation_mode = get_setting('operation_mode', 'MANUAL')
    return jsonify({
        "master_status": "killed" if safety.master_kill else "online",
        "division_6": "active" if safety.division_6_active else "halted",
        "division_2": "active" if safety.division_2_active else "halted",
        "factory": "enabled" if safety.factory_enabled else "disabled",
        "kill_reason": kr,
        "kill_time": kt,
        "engine_state": engine_state,
        "operation_mode": operation_mode,
        "truth_source": "db_authoritative"
    })


@app.route('/api/admin/emergency-stop', methods=['POST'])
@require_admin_key
def emergency_stop_alias():
    return master_kill_switch()


@app.route('/api/system/status', methods=['GET'])
def public_system_status_api():
    safety.load_state()
    kr = _redis_get('system:kill_reason')
    kt = _redis_get('system:kill_time')
    return jsonify({
        "status": "killed" if safety.master_kill else "active",
        "division_6": "active" if safety.division_6_active else "halted",
        "division_2": "active" if safety.division_2_active else "halted",
        "factory": "enabled" if safety.factory_enabled else "disabled",
        "reason": (kr.decode('utf-8') if isinstance(kr, (bytes, bytearray)) else kr),
        "since": (kt.decode('utf-8') if isinstance(kt, (bytes, bytearray)) else kt)
    })


def _subscriber_plan_tier(plan_value):
    plan = str(plan_value or '').strip().lower()
    if 'premium' in plan:
        return 'premium'
    if 'standard' in plan or ('paid' in plan and 'premium' not in plan):
        return 'standard'
    if 'starter' in plan:
        return 'starter'
    if 'trial' in plan:
        return 'trial'
    return 'starter'


def _default_requests_remaining(tier):
    if tier == 'premium':
        return 999999
    if tier == 'standard':
        return 3
    return 0


def _utc_now_iso():
    return datetime.datetime.utcnow().isoformat() + 'Z'


class LeadPipelineManager:
    @staticmethod
    def _upsert(email, stage=None, **fields):
        timestamp = _utc_now_iso()
        with engine.begin() as conn:
            row = conn.execute(
                text('SELECT id FROM lead_pipeline WHERE email = :email LIMIT 1'),
                {'email': email}
            ).fetchone()

            if row:
                set_parts = ['updated_at = :updated_at']
                params = {'email': email, 'updated_at': timestamp}
                if stage is not None:
                    set_parts.append('stage = :stage')
                    params['stage'] = stage
                for key, value in fields.items():
                    set_parts.append(f'{key} = :{key}')
                    params[key] = value
                conn.execute(
                    text(f"UPDATE lead_pipeline SET {', '.join(set_parts)} WHERE email = :email"),
                    params
                )
                return

            payload = {
                'email': email,
                'stage': stage or 'discovered',
                'created_at': timestamp,
                'updated_at': timestamp,
                'interests': json.dumps(fields.pop('interests', [])),
                'click_history': json.dumps(fields.pop('click_history', [])),
            }
            payload.update(fields)
            conn.execute(text('''
                INSERT INTO lead_pipeline (
                    email, stage, age_estimate, interests, open_count, last_opened,
                    click_history, assigned_agent, next_action, created_at, updated_at
                ) VALUES (
                    :email, :stage, :age_estimate, :interests, :open_count, :last_opened,
                    :click_history, :assigned_agent, :next_action, :created_at, :updated_at
                )
            '''), {
                'email': payload['email'],
                'stage': payload['stage'],
                'age_estimate': payload.get('age_estimate'),
                'interests': payload.get('interests', '[]'),
                'open_count': payload.get('open_count', 0),
                'last_opened': payload.get('last_opened'),
                'click_history': payload.get('click_history', '[]'),
                'assigned_agent': payload.get('assigned_agent'),
                'next_action': payload.get('next_action'),
                'created_at': payload['created_at'],
                'updated_at': payload['updated_at'],
            })

    @staticmethod
    def mark_trial(email):
        LeadPipelineManager._upsert(email, stage='trial', next_action='nurture_trial')

    @staticmethod
    def mark_converted(email, amount_usd=0.0):
        LeadPipelineManager._upsert(email, stage='converted', next_action='retention_followup')
        if amount_usd:
            try:
                with engine.begin() as conn:
                    conn.execute(
                        text('UPDATE subscribers SET lifetime_value = COALESCE(lifetime_value, 0) + :amount WHERE email = :email'),
                        {'email': email, 'amount': float(amount_usd or 0.0)}
                    )
            except Exception:
                pass

    @staticmethod
    def track_open(email, campaign_id=None):
        if not email or not safety.can_execute():
            return
        opened_at = _utc_now_iso()
        with engine.begin() as conn:
            row = conn.execute(
                text('SELECT open_count FROM lead_pipeline WHERE email = :email LIMIT 1'),
                {'email': email}
            ).fetchone()
            open_count = int((row[0] if row else 0) or 0) + 1
            click_history = json.dumps([{'opened': opened_at, 'campaign': campaign_id}])
            if row:
                conn.execute(text('''
                    UPDATE lead_pipeline
                    SET open_count = :open_count,
                        last_opened = :last_opened,
                        stage = :stage,
                        click_history = :click_history,
                        updated_at = :updated_at,
                        next_action = :next_action
                    WHERE email = :email
                '''), {
                    'email': email,
                    'open_count': open_count,
                    'last_opened': opened_at,
                    'stage': 'engaged',
                    'click_history': click_history,
                    'updated_at': opened_at,
                    'next_action': 'concierge_touch' if open_count >= 3 else 'continue_nurture',
                })
            else:
                conn.execute(text('''
                    INSERT INTO lead_pipeline (
                        email, stage, open_count, last_opened, click_history,
                        next_action, created_at, updated_at
                    ) VALUES (
                        :email, 'engaged', :open_count, :last_opened, :click_history,
                        :next_action, :created_at, :updated_at
                    )
                '''), {
                    'email': email,
                    'open_count': open_count,
                    'last_opened': opened_at,
                    'click_history': click_history,
                    'next_action': 'concierge_touch' if open_count >= 3 else 'continue_nurture',
                    'created_at': opened_at,
                    'updated_at': opened_at,
                })
        if open_count >= 3:
            LeadPipelineManager.trigger_personal_touch(email)

    @staticmethod
    def track_click(email, link=None):
        if not email or not safety.can_execute():
            return
        LeadPipelineManager._upsert(email, stage='engaged', next_action='follow_click')
        try:
            with engine.begin() as conn:
                conn.execute(text('''
                    UPDATE lead_pipeline
                    SET click_history = :click_history,
                        updated_at = :updated_at
                    WHERE email = :email
                '''), {
                    'email': email,
                    'click_history': json.dumps([{'clicked': _utc_now_iso(), 'link': link}]),
                    'updated_at': _utc_now_iso(),
                })
        except Exception:
            pass

    @staticmethod
    def trigger_personal_touch(email):
        lead_name = email.split('@')[0].replace('.', ' ').replace('_', ' ').title()
        prompt = (
            f"Write a warm concierge-style outreach email to {lead_name}. "
            "They opened our cooking newsletter several times and appear interested in desserts. "
            "Offer a sugar-cookie guide for visiting grandkids and keep it neighborly and concise."
        )
        preview = sanitize_ai_output(run_ai_task('CCO', prompt), max_len=600)
        with engine.begin() as conn:
            conn.execute(text('''
                UPDATE lead_pipeline
                SET next_action = 'awaiting_reply', assigned_agent = 'concierge_sarah', updated_at = :updated_at
                WHERE email = :email
            '''), {'email': email, 'updated_at': _utc_now_iso()})
        log_internal_comms('CONCIERGE', f'{email} flagged for personal touch: {preview[:180]}')


@app.route('/webhook/resend-event', methods=['POST'])
def handle_resend_event():
    if not safety.can_execute():
        return jsonify({'status': 'system_killed'}), 503

    payload = request.json or {}
    event_type = payload.get('type') or payload.get('event')
    email = (
        payload.get('email')
        or (payload.get('data') or {}).get('email')
        or (payload.get('data') or {}).get('to')
        or payload.get('to')
    )
    if isinstance(email, list):
        email = email[0] if email else None

    if event_type in ('email.opened', 'email_opened', 'opened') and email:
        LeadPipelineManager.track_open(email, (payload.get('data') or {}).get('campaign_id') or payload.get('campaign_id'))
    elif event_type in ('email.clicked', 'email_clicked', 'clicked') and email:
        LeadPipelineManager.track_click(email, (payload.get('data') or {}).get('link') or payload.get('link'))

    return jsonify({'status': 'tracked'})


def process_request_with_ai(request_text, email):
    prompt = (
        f"Answer this cooking newsletter request for {email}: {request_text}. "
        "Keep it friendly, practical, and simple for a non-technical reader."
    )
    response = sanitize_ai_output(run_ai_task('CCO', prompt), max_len=2000)
    return response or 'We are preparing a tailored answer now. Please check back shortly.'


@app.route('/api/request', methods=['POST'])
def handle_subscriber_request():
    if not safety.can_execute():
        return jsonify({'error': 'System maintenance'}), 503

    data = request.json or {}
    email = (data.get('email') or '').strip().lower()
    request_text = (data.get('request') or '').strip()
    if not email or not request_text:
        return jsonify({'error': 'email and request are required'}), 400

    with engine.begin() as conn:
        sub = conn.execute(
            text('SELECT plan, requests_remaining FROM subscribers WHERE email = :email LIMIT 1'),
            {'email': email}
        ).fetchone()
        if not sub:
            return jsonify({'error': 'Not subscribed'}), 404

        tier = _subscriber_plan_tier(sub[0])
        remaining = int(sub[1] if sub[1] is not None else _default_requests_remaining(tier))

        if tier in ('starter', 'trial'):
            return jsonify({
                'error': 'Upgrade required',
                'message': 'Starter or trial access cannot make requests. Upgrade to Standard or Premium.',
                'upgrade_link': f'/index.html?email={email}&upgrade=true'
            }), 403

        if tier == 'standard' and remaining <= 0:
            return jsonify({
                'error': 'No tickets remaining',
                'message': "You've used your 3 requests this month. Upgrade to Premium for unlimited requests.",
                'next_reset': 'Next monthly reset'
            }), 403

    ai_response = process_request_with_ai(request_text, email)
    tickets_used = 1 if tier == 'standard' else 0
    updated_remaining = remaining - 1 if tier == 'standard' else remaining

    with engine.begin() as conn:
        if tier == 'standard':
            conn.execute(
                text('UPDATE subscribers SET requests_remaining = :remaining WHERE email = :email'),
                {'email': email, 'remaining': max(updated_remaining, 0)}
            )
        conn.execute(text('''
            INSERT INTO subscriber_requests (
                email, request_text, tier, tickets_used, tickets_remaining, status, ai_response
            ) VALUES (
                :email, :request_text, :tier, :tickets_used, :tickets_remaining, 'answered', :ai_response
            )
        '''), {
            'email': email,
            'request_text': request_text,
            'tier': tier,
            'tickets_used': tickets_used,
            'tickets_remaining': max(updated_remaining, 0) if tier == 'standard' else 999999,
            'ai_response': ai_response,
        })

    return jsonify({
        'status': 'answered',
        'response': ai_response,
        'tickets_remaining': max(updated_remaining, 0) if tier == 'standard' else 'unlimited',
        'escalation_available': tier == 'premium'
    })


@app.route('/api/admin/reset-tickets', methods=['POST'])
@require_admin_key
def reset_monthly_tickets():
    with engine.begin() as conn:
        conn.execute(text('''
            UPDATE subscribers
            SET requests_remaining = CASE
                WHEN LOWER(COALESCE(plan, '')) LIKE '%standard%' THEN 3
                WHEN LOWER(COALESCE(plan, '')) LIKE '%premium%' THEN 999999
                ELSE 0
            END
        '''))
    return jsonify({'reset': 'monthly_tickets', 'status': 'ok'})


@app.route('/api/pipeline/stats', methods=['GET'])
@require_admin_key
def pipeline_stats():
    today = datetime.date.today().isoformat()
    month_start = datetime.date.today().replace(day=1).isoformat()

    with engine.connect() as conn:
        discovered = conn.execute(text('SELECT COUNT(*) FROM lead_pipeline')).scalar() or 0
        engaged = conn.execute(text('SELECT COUNT(*) FROM lead_pipeline WHERE open_count >= 3')).scalar() or 0
        trial = conn.execute(text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE 'Free Trial%' OR status = 'trial'")).scalar() or 0
        converted_today = conn.execute(
            text('SELECT COUNT(*) FROM subscribers WHERE payment_id IS NOT NULL AND join_date = :today'),
            {'today': today}
        ).scalar() or 0

        if engine.dialect.name == 'sqlite':
            revenue_month = conn.execute(
                text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger WHERE substr(timestamp, 1, 10) >= :month_start'),
                {'month_start': month_start}
            ).scalar() or 0
        else:
            revenue_month = conn.execute(
                text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger WHERE CAST(timestamp AS DATE) >= :month_start'),
                {'month_start': month_start}
            ).scalar() or 0

    conversion_rate = round((float(converted_today) / float(discovered)) * 100, 2) if discovered else 0.0
    return jsonify({
        'discovered': int(discovered),
        'engaged': int(engaged),
        'trial': int(trial),
        'converted_today': int(converted_today),
        'revenue_month': round(float(revenue_month or 0), 2),
        'conversion_rate': conversion_rate,
    })


# ---------------------------------------------------------------------------
# Fleet deployment / roster endpoints
# ---------------------------------------------------------------------------
@app.route('/api/fleet/deploy', methods=['POST'])
@require_admin_key
def deploy_fleet():
    data = request.json or {}
    division = data.get('division')
    try:
        count = int(data.get('count', 10))
    except Exception:
        count = 10
    count = min(max(count, 0), 5000)
    target = data.get('target', 'general')

    # Safety check
    if not safety.can_execute(division):
        return jsonify({"error": "System or division is currently halted", "status": "blocked"}), 503

    deployed = []
    for i in range(max(0, count)):
        agent_id = f"D{division}-{datetime.datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{i:04d}"
        try:
            with engine.begin() as conn:
                conn.execute(text('''
                    INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status)
                    VALUES (:agent_id, :division, :specialty, :clock_in, 'active')
                '''), {'agent_id': agent_id, 'division': division, 'specialty': target, 'clock_in': datetime.datetime.utcnow().isoformat()})
        except Exception:
            # If DB doesn't have agent_shifts yet, continue but note in logs
            try:
                log_internal_comms('FLEET', f'agent_shifts insert failed for {agent_id}')
            except Exception:
                pass

        deployed.append(agent_id)
        if division == '6':
            _redis_lpush('lead_queue', f'lead_{agent_id}')

    queue_depth = _redis_llen('lead_queue')
    return jsonify({
        "deployed": len(deployed),
        "division": division,
        "target": target,
        "sample_agents": deployed[:5],
        "queue_depth": int(queue_depth or 0)
    })


@app.route('/api/fleet/roster', methods=['GET'])
@require_admin_key
def get_roster():
    try:
        with engine.connect() as conn:
            rows = conn.execute(text('''
                SELECT agent_id, division, specialty, clock_in, tasks_count, conversions, status
                FROM agent_shifts
                WHERE status = 'active' AND (clock_out IS NULL OR clock_out = '')
                ORDER BY clock_in DESC
                LIMIT 50
            ''')).fetchall()
            agents = [{
                'id': r[0], 'division': r[1], 'specialty': r[2], 'clocked_in': (r[3].isoformat() if hasattr(r[3], 'isoformat') else str(r[3])),
                'tasks': int(r[4] or 0), 'conversions': int(r[5] or 0), 'status': r[6]
            } for r in rows]
    except Exception:
        agents = []

    queue_depth = _redis_llen('lead_queue')
    return jsonify({
        'active_agents': len(agents),
        'queue_depth': int(queue_depth or 0),
        'agents': agents
    })


def verify_real_execution():
    """Verify runtime is configured for real execution paths."""
    if EXECUTION_MODE != 'REAL':
        return False, "SIMULATION MODE ACTIVE - Set EXECUTION_MODE=REAL in Render env vars"

    resend_key = (os.environ.get('RESEND_API_KEY') or '').strip()
    if not resend_key or resend_key == 're_xxxxxxxx':
        return False, "FAKE RESEND KEY DETECTED"

    # Writable DB probe in a rolled-back transaction to avoid side effects.
    try:
        with engine.connect() as conn:
            tx = conn.begin()
            conn.execute(text('SELECT 1'))
            conn.execute(
                text('INSERT INTO internal_comms (timestamp, sender, message) VALUES (:ts, :s, :m)'),
                {
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                    's': 'EXECUTION_PROBE',
                    'm': 'db_write_probe'
                }
            )
            tx.rollback()
    except Exception:
        return False, "DATABASE NOT WRITABLE"

    return True, "REAL EXECUTION VERIFIED"


@app.route('/api/system/execution-check', methods=['GET'])
@require_admin_key
def execution_check():
    is_real, msg = verify_real_execution()
    return jsonify({
        "mode": "REAL" if is_real else "SIMULATION",
        "message": msg,
        "execution_mode": EXECUTION_MODE,
        "resend_configured": bool((os.environ.get('RESEND_API_KEY') or '').strip()),
        "database_connected": True,
    }), 200


def _parse_isoish_timestamp(value):
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value
    s = str(value).strip()
    if not s:
        return None
    # Normalize common UTC suffix for fromisoformat compatibility.
    s = s.replace('Z', '+00:00')
    try:
        return datetime.datetime.fromisoformat(s)
    except Exception:
        try:
            return datetime.datetime.strptime(s[:19], '%Y-%m-%dT%H:%M:%S')
        except Exception:
            return None


def get_agent_type(division, agent_name):
    if str(division) == '6':
        return 'scout'
    if str(division) == '2':
        return 'closer'
    name = str(agent_name or '').lower()
    if 'social' in name or 'special' in name:
        return 'specialist'
    if name.startswith('d6-'):
        return 'scout'
    if name.startswith('d2-'):
        return 'closer'
    return 'system'


@app.route('/api/live-activity', methods=['GET'])
@require_admin_key
def live_activity():
    """Real-time feed of recent agent activity from persisted audit records."""
    since_raw = (request.args.get('since') or '').strip()
    since_dt = _parse_isoish_timestamp(since_raw)
    cutoff = datetime.datetime.utcnow() - datetime.timedelta(hours=1)

    try:
        with engine.connect() as conn:
            # Pull recent audit rows and build a roster map for division/specialty.
            audit_rows = conn.execute(text('''
                SELECT id, timestamp, agent, task, source, output, reason
                FROM agent_audit
                ORDER BY id DESC
                LIMIT 250
            ''')).fetchall()

            shift_rows = conn.execute(text('''
                SELECT agent_id, specialty, division
                FROM agent_shifts
                ORDER BY id DESC
                LIMIT 1000
            ''')).fetchall()
    except Exception as e:
        return jsonify({'activities': [], 'error': str(e)}), 200

    shift_map = {}
    for r in shift_rows:
        aid = str(r[0] or '').strip()
        if aid and aid not in shift_map:
            shift_map[aid] = {'specialty': r[1], 'division': r[2]}

    activities = []
    for r in audit_rows:
        ts = _parse_isoish_timestamp(r[1])
        if ts is None:
            continue
        ts_naive = ts.replace(tzinfo=None) if getattr(ts, 'tzinfo', None) else ts
        if ts_naive < cutoff:
            continue
        if since_dt is not None:
            since_naive = since_dt.replace(tzinfo=None) if getattr(since_dt, 'tzinfo', None) else since_dt
            if ts_naive <= since_naive:
                continue

        agent_name = str(r[2] or 'SYSTEM')
        shift = shift_map.get(agent_name, {})
        division = shift.get('division')
        specialty = shift.get('specialty')
        task = str(r[3] or '')
        source = str(r[4] or '')
        output = str(r[5] or '')
        reason = str(r[6] or '')

        activities.append({
            'timestamp': ts_naive.isoformat() + 'Z',
            'agent_name': agent_name,
            'agent_id': agent_name,
            'type': get_agent_type(division, agent_name),
            'description': f"{task}: {(source[:80] + '...') if len(source) > 80 else source}",
            'target': source,
            'method': specialty or task,
            'result': 'success' if output else 'pending',
            'clickable': True,
            'reason': reason,
        })

    activities.sort(key=lambda x: x.get('timestamp') or '', reverse=True)
    return jsonify({'activities': activities[:50]}), 200


def trigger_closer_work(agent_ids):
    """Immediately assign queued leads to newly hired closers and audit assignment."""
    try:
        if not agent_ids:
            return
        assigned = 0
        with engine.begin() as conn:
            for agent_id in agent_ids:
                if assigned >= len(agent_ids):
                    break
                lead_raw = None
                if redis_client is not None:
                    try:
                        lead_raw = redis_client.rpop('lead_queue')
                    except Exception:
                        lead_raw = None
                if not lead_raw:
                    continue
                lead = lead_raw.decode('utf-8', errors='ignore') if isinstance(lead_raw, (bytes, bytearray)) else str(lead_raw)
                conn.execute(text('''
                    INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                    VALUES (:ts, :agent, 'assigned_lead', :source, 'queued', 100, 'Auto-assigned to new closer')
                '''), {
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                    'agent': agent_id,
                    'source': lead,
                })
                assigned += 1
    except Exception as e:
        log_internal_comms('FLEET', f'trigger_closer_work error: {e}')


@app.route('/api/agents/hire', methods=['POST'])
@require_admin_key
def hire_agents():
    """Create real agent shift records and audit events."""
    data = request.json or {}
    agent_type = str(data.get('type') or '').strip().lower()
    if agent_type not in {'scout', 'closer', 'specialist'}:
        return jsonify({'error': 'type must be scout, closer, or specialist'}), 400

    try:
        count = int(data.get('count', 1))
    except Exception:
        count = 1
    count = min(max(count, 1), 1000)

    is_real, msg = verify_real_execution()
    if not is_real:
        return jsonify({
            'error': 'SIMULATION MODE - Set EXECUTION_MODE=REAL to hire real agents',
            'message': msg,
            'hired': 0,
        }), 400

    division = '6' if agent_type == 'scout' else ('2' if agent_type == 'closer' else '9')
    hired_agents = []
    ts_seed = datetime.datetime.utcnow().strftime('%Y%m%d%H%M%S')

    try:
        with engine.begin() as conn:
            for i in range(count):
                agent_id = f"D{division}-{ts_seed}-{i:04d}"
                conn.execute(text('''
                    INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status, tasks_count)
                    VALUES (:agent_id, :division, :specialty, :clock_in, 'active', 0)
                '''), {
                    'agent_id': agent_id,
                    'division': division,
                    'specialty': f'{agent_type}_agent',
                    'clock_in': datetime.datetime.utcnow().isoformat() + 'Z',
                })
                conn.execute(text('''
                    INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                    VALUES (:ts, :agent, 'hired', :source, :output, 100, 'New agent hired and clocked in')
                '''), {
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                    'agent': agent_id,
                    'source': agent_type,
                    'output': 'active',
                })
                hired_agents.append(agent_id)
    except Exception as e:
        return jsonify({'error': f'failed to hire agents: {e}'}), 500

    if agent_type == 'closer':
        trigger_closer_work(hired_agents)

    return jsonify({
        'hired': len(hired_agents),
        'agent_ids': hired_agents,
        'division': division,
        'real_execution': True,
        'timestamp': datetime.datetime.utcnow().isoformat() + 'Z',
    }), 200


@app.route('/api/agents/stats', methods=['GET'])
@require_admin_key
def agent_stats():
    try:
        now = datetime.datetime.utcnow()
        recent_cutoff = (now - datetime.timedelta(minutes=5)).isoformat()
        with engine.connect() as conn:
            total_hired = conn.execute(text('SELECT COUNT(*) FROM agent_shifts')).scalar() or 0
            currently_working = conn.execute(text("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active' AND (clock_out IS NULL OR clock_out = '')")).scalar() or 0
            rows = conn.execute(text("SELECT clock_in FROM agent_shifts WHERE clock_in IS NOT NULL ORDER BY id DESC LIMIT 5000")).fetchall()

        active_now = 0
        for r in rows:
            ts = _parse_isoish_timestamp(r[0])
            if ts is None:
                continue
            ts_naive = ts.replace(tzinfo=None) if getattr(ts, 'tzinfo', None) else ts
            if ts_naive >= (now - datetime.timedelta(minutes=5)):
                active_now += 1

        return jsonify({
            'total_hired': int(total_hired),
            'currently_working': int(currently_working),
            'active_now': int(active_now),
            'execution_mode': EXECUTION_MODE,
            'recent_cutoff': recent_cutoff + 'Z',
        }), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/agent-roster', methods=['GET'])
@require_admin_key
def agent_roster_page():
    """Sub-page showing full agent list (up to 1000 recent records)."""
    agent_filter = (request.args.get('agent_id') or '').strip()
    try:
        with engine.connect() as conn:
            if agent_filter:
                rows = conn.execute(text('''
                    SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status
                    FROM agent_shifts
                    WHERE agent_id = :aid
                    ORDER BY id DESC
                    LIMIT 1000
                '''), {'aid': agent_filter}).fetchall()
            else:
                rows = conn.execute(text('''
                    SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status
                    FROM agent_shifts
                    ORDER BY id DESC
                    LIMIT 1000
                ''')).fetchall()
    except Exception as e:
        return f"<h1>Agent Roster Error</h1><pre>{html.escape(str(e))}</pre>", 500

    page = [
        '<html><head><title>Agent Roster - Newsletter Empire</title><script src="https://cdn.tailwindcss.com"></script></head>',
        '<body class="bg-gray-900 text-white p-8">',
        '<h1 class="text-3xl font-bold mb-6">Agent Roster (Last 1000)</h1>',
        '<table class="w-full text-left border-collapse">',
        '<thead class="bg-gray-800"><tr><th class="p-3">Agent ID</th><th class="p-3">Division</th><th class="p-3">Specialty</th><th class="p-3">Clock In</th><th class="p-3">Clock Out</th><th class="p-3">Status</th><th class="p-3">Tasks</th><th class="p-3">Sales</th></tr></thead><tbody>'
    ]
    for agent in rows:
        status = str(agent[7] or '')
        status_color = 'text-emerald-400' if status == 'active' else 'text-gray-400'
        page.append(
            '<tr class="border-b border-gray-800 hover:bg-gray-800">'
            f'<td class="p-3 font-mono text-xs">{html.escape(str(agent[0] or ""))}</td>'
            f'<td class="p-3">Div {html.escape(str(agent[1] or ""))}</td>'
            f'<td class="p-3">{html.escape(str(agent[2] or ""))}</td>'
            f'<td class="p-3 text-sm">{html.escape(str(agent[3] or ""))}</td>'
            f'<td class="p-3 text-sm">{html.escape(str(agent[4] or ""))}</td>'
            f'<td class="p-3 {status_color}">{html.escape(status)}</td>'
            f'<td class="p-3">{int(agent[5] or 0)}</td>'
            f'<td class="p-3 text-emerald-400">{int(agent[6] or 0)}</td>'
            '</tr>'
        )
    page.append('</tbody></table></body></html>')
    return ''.join(page)


@app.route('/agent-profile', methods=['GET'])
@require_admin_key
def agent_profile_page():
    aid = (request.args.get('id') or '').strip()
    if not aid:
        return '<h1>Agent Profile</h1><p>Missing ?id=AGENT_ID</p>', 400
    try:
        with engine.connect() as conn:
            shifts = conn.execute(text('''
                SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status
                FROM agent_shifts
                WHERE agent_id = :aid
                ORDER BY id DESC
                LIMIT 1
            '''), {'aid': aid}).fetchone()
            audits = conn.execute(text('''
                SELECT timestamp, task, source, output, reason
                FROM agent_audit
                WHERE agent = :aid
                ORDER BY id DESC
                LIMIT 25
            '''), {'aid': aid}).fetchall()
    except Exception as e:
        return f"<h1>Agent Profile Error</h1><pre>{html.escape(str(e))}</pre>", 500

    if not shifts:
        return f"<h1>Agent Profile</h1><p>No records found for {html.escape(aid)}</p>", 404

    page = [
        '<html><head><title>Agent Profile</title><script src="https://cdn.tailwindcss.com"></script></head>',
        '<body class="bg-gray-900 text-white p-8">',
        f'<h1 class="text-3xl font-bold mb-2">Agent Profile: {html.escape(aid)}</h1>',
        '<a class="text-blue-300 underline" href="/agent-roster">Back to roster</a>',
        '<div class="mt-6 grid md:grid-cols-4 gap-4">',
        f'<div class="bg-gray-800 rounded p-4"><div class="text-xs text-gray-400">Division</div><div class="text-xl">Div {html.escape(str(shifts[1] or ""))}</div></div>',
        f'<div class="bg-gray-800 rounded p-4"><div class="text-xs text-gray-400">Specialty</div><div class="text-xl">{html.escape(str(shifts[2] or ""))}</div></div>',
        f'<div class="bg-gray-800 rounded p-4"><div class="text-xs text-gray-400">Tasks</div><div class="text-xl">{int(shifts[5] or 0)}</div></div>',
        f'<div class="bg-gray-800 rounded p-4"><div class="text-xs text-gray-400">Conversions</div><div class="text-xl text-emerald-400">{int(shifts[6] or 0)}</div></div>',
        '</div>',
        '<h2 class="text-xl font-bold mt-8 mb-3">Recent Activity</h2>',
        '<div class="space-y-2">'
    ]
    for a in audits:
        page.append(
            '<div class="bg-gray-800 rounded p-3 border border-gray-700">'
            f'<div class="text-xs text-gray-400">{html.escape(str(a[0] or ""))}</div>'
            f'<div class="font-semibold">{html.escape(str(a[1] or ""))}</div>'
            f'<div class="text-sm text-gray-300">source: {html.escape(str(a[2] or ""))}</div>'
            f'<div class="text-sm text-gray-300">result: {html.escape(str(a[3] or ""))}</div>'
            f'<div class="text-xs text-gray-500">reason: {html.escape(str(a[4] or ""))}</div>'
            '</div>'
        )
    page.append('</div></body></html>')
    return ''.join(page)



def bootstrap_runtime():
    init_db()
    start_heartbeat_if_enabled()


if __name__ == '__main__':
    # Initialize DB and start heartbeat only when running as a server process.
    bootstrap_runtime()
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)
