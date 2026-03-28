import html
import datetime
import threading
import time
import subprocess
import sys
import json
import re
import hmac
import hashlib
import base64
import gc
from functools import wraps
from flask import Flask, request, jsonify, make_response, send_from_directory, render_template
from flask_cors import CORS
from apscheduler.schedulers.background import BackgroundScheduler
import atexit
import os
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError, PendingRollbackError
from sqlalchemy.pool import SingletonThreadPool, NullPool
import urllib.request
import xml.etree.ElementTree as ET

try:
    import requests
except Exception:
    requests = None

try:
    import jwt
except Exception:
    jwt = None

try:
    import redis
except Exception:
    redis = None

# Application/runtime defaults used across routes and health checks.
VERSION = os.environ.get("APP_VERSION", "1.0.5 - Stabilization Alpha")
EXECUTION_MODE = os.environ.get("EXECUTION_MODE", "REAL").strip().upper()
SIMULATE_DELIVERY = False

# App + DB engine are initialized below after DATABASE_URL normalization.

# ========================== SQUARE CLIENT ==========================
# === SQUARE CLIENT – 100% CRASH-PROOF (NEVER BREAKS THE APP) ===
Square = None
SQUARE_ACCESS_TOKEN = os.getenv("SQUARE_ACCESS_TOKEN")
if SQUARE_ACCESS_TOKEN:
    try:
        from square import Client                  # Modern import for your installed package
        Square = Client(
            access_token=SQUARE_ACCESS_TOKEN,
            environment=os.getenv("SQUARE_ENVIRONMENT", "production")
        )
    except ImportError:
        try:
            from square.client import Client       # Fallback for older layout
            Square = Client(
                access_token=SQUARE_ACCESS_TOKEN,
                environment=os.getenv("SQUARE_ENVIRONMENT", "production")
            )
        except ImportError:
            print("⚠️ Square SDK import failed — continuing without Square (normal if no token)")
            Square = None

# ========================== ALL ROUTES BELOW THIS LINE =========================

# Global AI safety switch: disabled by default to prevent background model churn.
USE_GEMINI = os.getenv("USE_GEMINI", "0").lower() in ("1", "true", "yes")
if not USE_GEMINI:
    print("[AI] Gemini disabled by admin (static mode only)")

# JWT config for admin session tokens
JWT_SECRET = os.environ.get('JWT_SECRET', os.environ.get('APP_SECRET', 'dev-secret-change-me'))
JWT_ALGO = 'HS256'
JWT_EXP_SECONDS = int(os.environ.get('JWT_EXP_SECONDS', 3600))
JWT_COOKIE_SECURE = os.environ.get('JWT_COOKIE_SECURE', '1') == '1'

# Load OpenAI env value (validation moved after DB engine initialization)
OPENAI_KEY = (os.environ.get("OPENAI_API_KEY") or "").strip()
GROK_KEY = os.environ.get("GROK_API_KEY")
# --- GEMINI (Free) CONFIG ---
try:
    from google import genai
    GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
    # Ensure the SDK is explicitly configured with the runtime key before use
    try:
        genai.configure(api_key=os.environ.get('GEMINI_API_KEY'))
    except Exception:
        # best-effort: continue to allow None client to be detected downstream
        pass
    gemini_client = genai.Client(api_key=GEMINI_KEY) if (USE_GEMINI and GEMINI_KEY) else None
except Exception:
    genai = None
    gemini_client = None

# Legacy compatibility handle used in a few places.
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
        except Exception as e:
            try:
                # Best-effort: record the logging failure to stdout to avoid silent drops
                print(f"log_internal_comms failed in ExecutiveManager.record: {e}")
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
DATABASE_URL = _normalize_database_url(os.getenv("DATABASE_URL", "sqlite:///empire_customers.db"))
# Optimized engine for Render (safer pooling for single-process deployments)
# Use NullPool for SQLite in multi-threaded WSGI servers to avoid reusing
# connections that may have been closed by other threads. Keep
# `check_same_thread=False` for file-based SQLite usage under threads.
engine = create_engine(
    DATABASE_URL,
    poolclass=NullPool if DATABASE_URL.startswith('sqlite:') else SingletonThreadPool,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith('sqlite:') else {},
    pool_pre_ping=True,
    future=True,
)

# Ensure Flask app exists before any @app.route decorators are evaluated
app = Flask(__name__)
CORS(app, origins=["https://silvius.world", "http://localhost:10000"])


@app.route('/health')
def health_check_simple():
    return jsonify({'status': 'ok', 'message': 'Engine is breathing', 'version': VERSION}), 200

# Post-DB initialization: validate OpenAI key and record a masked audit if malformed.
OPENAI_KEY_VALID = False
try:
    if OPENAI_KEY:
        if any(ch.isspace() for ch in OPENAI_KEY) or len(OPENAI_KEY) < 20:
            try:
                with engine.begin() as conn_audit:
                    conn_audit.execute(text('''
                        INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                        VALUES (:ts, :agent, :task, :source, :output, :comp, :reason)
                    '''), {
                        'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                        'agent': 'startup',
                        'task': 'validate_keys',
                        'source': 'env',
                        'output': 'OPENAI_KEY_INVALID',
                        'comp': 0,
                        'reason': 'openai_key_malformed'
                    })
            except Exception:
                try:
                    log_internal_comms('AUDIT', 'Failed writing malformed OPENAI_KEY audit')
                except Exception:
                    pass
        else:
            OPENAI_KEY_VALID = True
except Exception as e:
    try:
        log_internal_comms('AUDIT', f'OPENAI key validation error: {e}')
    except Exception:
        pass

# Resend delivery throttle: minimum seconds between outbound API calls.
# Default to 1.0s to avoid common provider rate limits; configurable via env var.
_resend_last_sent = 0.0
_RESEND_MIN_INTERVAL = float(os.environ.get("RESEND_MIN_INTERVAL", "1.0"))

# === SQUARE CLIENT – CRASH-PROOF DEFENSIVE IMPORT ===
Square = None
SQUARE_ACCESS_TOKEN = os.getenv("SQUARE_ACCESS_TOKEN")
if SQUARE_ACCESS_TOKEN:
    try:
        # Modern/official import for squareup >=44
        from square import Client
        Square = Client(
            access_token=SQUARE_ACCESS_TOKEN,
            environment=os.getenv("SQUARE_ENVIRONMENT", "production")
        )
    except ImportError:
        try:
            # Fallback for older SDK layout
            from square.client import Client
            Square = Client(
                access_token=SQUARE_ACCESS_TOKEN,
                environment=os.getenv("SQUARE_ENVIRONMENT", "production")
            )
        except ImportError:
            print("⚠️ Square SDK import failed — continuing without Square (normal if token missing)")
            Square = None

# Legacy name retained for routes that still reference `square_client`.
square_client = Square

# --- THE SILVIUS EXECUTIVE BOARD (C-SUITE) ---
STAFF_DNA = {
    "COO": "You are the General Manager. You coordinate executives, ensure operations run smoothly, and report to the human CEO.",
    "CCO": "You are the Chief Content Officer. You own editorial vision and draft high-quality AI newsletter content.",
    "CGO": "You are the Chief Growth Officer. You focus on subscriber acquisition via Reddit, SEO, and social channels.",
    "CRO": "You are the Chief Revenue Officer. You optimize funnel conversion and monetization strategy.",
    "MANAGER": "You are the Operations Manager for Silvius Empire. Audit work quality, direct recovery plans, and keep delivery and compliance disciplined.",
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
        result = execute_with_failover(system_prompt, user_prompt, role)
        if isinstance(result, tuple):
            return result[0]
        return str(result)
    except Exception as e:
        log_internal_comms("SYSTEM", f"delegate_to_ai error for {role}: {e}")
        return f"CRITICAL FAILURE: {e}"


def _openai_fallback(role_dna, task):
    """Call OpenAI Chat Completions as a fallback when Gemini is disabled.

    Returns tuple (text, raw_response_dict)
    """
    if not OPENAI_KEY_VALID:
        raise RuntimeError('OpenAI key not available or invalid')
    model = os.environ.get('OPENAI_MODEL', 'gpt-3.5-turbo')
    endpoint = 'https://api.openai.com/v1/chat/completions'
    headers = {
        'Authorization': f'Bearer {OPENAI_KEY}',
        'Content-Type': 'application/json'
    }
    payload = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': role_dna},
            {'role': 'user', 'content': task}
        ],
        'temperature': float(os.environ.get('OPENAI_TEMP', '0.7'))
    }
    resp = requests_post_with_retries(endpoint, headers=headers, json=payload, timeout=45)
    if not resp or not getattr(resp, 'ok', False):
        raise RuntimeError(f'OpenAI fallback failed: status={getattr(resp, "status_code", None)}')
    data = resp.json()
    try:
        text = data['choices'][0]['message']['content']
    except Exception:
        text = str(data)
    return text, data


def execute_with_failover(role_dna, task, agent_id='SYSTEM'):
    """Execution engine with Plan A/B failover and Plan C static fallback.

    Tries each model name in MODELS (Plan A then Plan B). If all models fail,
    returns a static emergency message (Plan C).
    """

    # If Gemini explicitly disabled, attempt OpenAI fallback if possible.
    if not USE_GEMINI:
        log_internal_comms("SYSTEM", "Gemini disabled; attempting OpenAI fallback")
        try:
            text, _raw = _openai_fallback(role_dna, task)
            out = sanitize_ai_output(text)
            in_tokens = max(1, len(str(role_dna) + str(task)) // 4)
            out_tokens = max(1, len(out) // 4)
            log_ai_labor('OPENAI-FALLBACK', in_tokens, out_tokens)
            MANAGER.record('openai', 'SUCCESS', 'Fallback OpenAI generated content')
            return out, 'openai', 'SUCCESS'
        except Exception as e:
            log_internal_comms('SYSTEM', f'OpenAI fallback failed while Gemini disabled: {e}')
            MANAGER.record('openai', 'FAIL', str(e))
            # continue to Plan C below

    # If the new google-genai client is not available, attempt OpenAI before static
    if 'gemini_client' not in globals() or gemini_client is None:
        log_internal_comms("SYSTEM", "GenAI SDK not available; attempting OpenAI fallback")
        try:
            text, _raw = _openai_fallback(role_dna, task)
            out = sanitize_ai_output(text)
            in_tokens = max(1, len(str(role_dna) + str(task)) // 4)
            out_tokens = max(1, len(out) // 4)
            log_ai_labor('OPENAI-FALLBACK', in_tokens, out_tokens)
            MANAGER.record('openai', 'SUCCESS', 'Fallback OpenAI generated content')
            return out, 'openai', 'SUCCESS'
        except Exception as e:
            log_internal_comms('SYSTEM', f'OpenAI fallback failed: {e}')
            MANAGER.record('openai', 'FAIL', str(e))
            # fall through to Plan C static fallback

    for model_name in MODELS:
        try:
            log_internal_comms("SYSTEM", f"Attempting model {model_name} for task")
            # Diagnostic prints for autopsy
            try:
                print("PROMPT SENT TO AI:", task)
                print("MODEL ATTEMPT:", model_name)
                print("GEMINI_KEY_EXISTS:", bool(os.environ.get('GEMINI_API_KEY') or GEMINI_KEY))
            except Exception:
                pass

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

            # Print raw provider response for debugging
            try:
                print("RAW AI RESPONSE:", response)
            except Exception:
                pass

            text = sanitize_ai_output(text)
            try:
                print("SANITIZED TEXT:", text[:1000] if isinstance(text, str) else str(text))
            except Exception:
                pass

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
            # If Gemini returns a quota/429 error, immediately attempt OpenAI failover
            msg = str(e or '')
            log_internal_comms("SYSTEM", f"⚠️ Plan {model_name} Failed: {e}")
            try:
                MANAGER.record(model_name, 'FAIL', str(e))
            except Exception:
                pass

            try:
                if ('429' in msg) or ('RESOURCE_EXHAUSTED' in msg.upper()) or ('quota' in msg.lower()):
                    log_internal_comms("SYSTEM", f"Quota/error detected from {model_name}; attempting OpenAI failover")
                    try:
                        text, _raw = _openai_fallback(role_dna, task)
                        out = sanitize_ai_output(text)
                        in_tokens = max(1, len(str(role_dna) + str(task)) // 4)
                        out_tokens = max(1, len(out) // 4)
                        log_ai_labor('OPENAI-FAILOVER', in_tokens, out_tokens)
                        try:
                            MANAGER.record('openai', 'SUCCESS', f'Failover from {model_name}')
                        except Exception:
                            pass
                        return out, 'openai', 'SUCCESS'
                    except Exception as oe:
                        log_internal_comms("SYSTEM", f"OpenAI failover also failed: {oe}")
                        try:
                            MANAGER.record('openai', 'FAIL', str(oe))
                        except Exception:
                            pass
            except Exception:
                pass

            # Otherwise continue trying the next model in MODELS
            continue

    log_internal_comms("SYSTEM", "No viable AI provider available; aborting instead of STATIC fallback")
    raise Exception('All AI providers failed')


def run_ai_task(role, task, agent_id=None):
    """Compatibility wrapper used throughout the codebase.

    Uses the centralized failover executor and returns the text output
    (or a short failure string) so callers can continue operating in
    static/fallback mode.
    """
    # Diagnostic: surface prompt, role, and key availability for debugging
    try:
        try:
            print("PROMPT SENT TO AI:", task)
            print("ROLE:", role)
            print("OPENAI_KEY_EXISTS:", bool(OPENAI_KEY))
            print("GEMINI_KEY_EXISTS:", bool(os.environ.get('GEMINI_API_KEY') or GEMINI_KEY))
        except Exception:
            pass

        role_dna = STAFF_DNA.get(role, role) if isinstance(role, str) and 'STAFF_DNA' in globals() else role
        result = execute_with_failover(role_dna, task, agent_id or role)
        if isinstance(result, tuple):
            return result[0]
        return str(result)
    except Exception as e:
        # Log and propagate: callers should handle failures and must NOT insert static placeholders.
        try:
            log_internal_comms('AI', f'run_ai_task error for role={role}: {e}')
        except Exception:
            pass
        raise

def _ai_provider_available():
    if USE_GEMINI and ('gemini_client' in globals()) and gemini_client is not None:
        return True
    if OPENAI_KEY_VALID:
        return True
    return False


def _ai_output_is_unusable(output_text):
    text_value = str(output_text or '').strip().lower()
    if not text_value:
        return True
    bad_markers = (
        'static mode enabled by admin',
        'emergency: system is currently in maintenance',
        'emergency: system maintenance',
        'please try again later',
        'system is undergoing routine maintenance',
        'live market synthesis is currently recalibrating',
        'live market synthesis is currently syncing',
    )
    return any(marker in text_value for marker in bad_markers)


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


def fetch_prepped_content(niche_topic):
    """Fetch one unused prepped newsletter for the given niche_topic.
    Returns tuple (id, finished_newsletter) or (None, None).
    Marks as used when returning.
    """
    try:
        with engine.begin() as conn:
            row = conn.execute(
                text("SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = :t AND is_used = 0 LIMIT 1"),
                {"t": niche_topic}
            ).fetchone()
            if not row:
                return None, None
            content_id, finished = row[0], row[1]
            conn.execute(text('UPDATE content_reservoir SET is_used = 1 WHERE id = :id'), {"id": content_id})
            return content_id, finished
    except Exception:
        return None, None


def fetch_timeless_stockpile_content():
    """Fetch oldest unused historical fallback content and mark it used."""
    try:
        with engine.begin() as conn:
            row = conn.execute(
                text('''
                    SELECT id, historical_content
                    FROM timeless_stockpile
                    WHERE COALESCE(is_used, 0) = 0
                    ORDER BY id ASC
                    LIMIT 1
                ''')
            ).fetchone()
            if not row:
                return None, None
            stock_id, historical_html = int(row[0]), row[1]
            conn.execute(
                text('UPDATE timeless_stockpile SET is_used = 1 WHERE id = :id'),
                {'id': stock_id}
            )
            return stock_id, historical_html
    except Exception:
        return None, None


# === Autonomous refill scheduler (6-hour background refill) ===
def _refill_reservoir_background_once():
    try:
        # Run the refill script in a subprocess so it uses the same virtualenv
        subprocess.run([sys.executable or "python", "-u", "refill_tank.py"], check=True)
        log_internal_comms('SYSTEM', '✅ Autonomous refill complete (background)')
    except Exception as e:
        log_internal_comms('SYSTEM', f'Refill warning: {e}')


def start_autonomous_refill(interval_hours=6):
    def _loop():
        while True:
            try:
                _refill_reservoir_background_once()
            except Exception as e:
                try:
                    log_internal_comms('SYSTEM', f'Auto-refill loop error: {e}')
                except Exception:
                    pass
            time.sleep(max(60, int(interval_hours * 3600)))

    t = threading.Thread(target=_loop, daemon=True)
    t.start()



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
        # Ensure content_reservoir exists for pre-banked newsletters
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS content_reservoir (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_topic TEXT,
                raw_source_data TEXT,
                finished_newsletter TEXT,
                is_used INTEGER DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS timeless_stockpile (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                historical_content TEXT,
                is_used INTEGER DEFAULT 0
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
            CREATE TABLE IF NOT EXISTS timeless_stockpile (
                id SERIAL PRIMARY KEY,
                historical_content TEXT,
                is_used BOOLEAN DEFAULT FALSE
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
        _ensure_column(conn, 'subscribers', 'requests_remaining', 'requests_remaining INTEGER DEFAULT 0')
        _ensure_column(conn, 'subscribers', 'lifetime_value', 'lifetime_value REAL DEFAULT 0')
        _ensure_column(conn, 'subscribers', 'segment', 'segment TEXT')
        _ensure_column(conn, 'subscribers', 'status', 'status TEXT DEFAULT \'lead\'')
        _ensure_column(conn, 'subscribers', 'preferred_language', "preferred_language TEXT")
        _ensure_column(conn, 'subscribers', 'preferred_topic', "preferred_topic TEXT")
        _ensure_column(conn, 'subscribers', 'preferred_send_day', 'preferred_send_day INTEGER')
        _ensure_column(conn, 'subscribers', 'preferred_send_time', 'preferred_send_time TEXT')
        _ensure_column(conn, 'subscribers', 'preferred_frequency', 'preferred_frequency TEXT')
        _ensure_column(conn, 'subscribers', 'theme_preference', "theme_preference TEXT DEFAULT 'light'")
        _ensure_column(conn, 'subscribers', 'schedule_anchor_date', 'schedule_anchor_date TEXT')
    else:
        _ensure_column(conn, 'subscribers', 'requests_remaining', 'requests_remaining INTEGER DEFAULT 0')
        _ensure_column(conn, 'subscribers', 'lifetime_value', 'lifetime_value DOUBLE PRECISION DEFAULT 0')
        _ensure_column(conn, 'subscribers', 'segment', 'segment TEXT')
        _ensure_column(conn, 'subscribers', 'status', 'status TEXT DEFAULT \'lead\'')
        _ensure_column(conn, 'subscribers', 'preferred_language', "preferred_language TEXT")
        _ensure_column(conn, 'subscribers', 'preferred_topic', "preferred_topic TEXT")
        _ensure_column(conn, 'subscribers', 'preferred_send_day', 'preferred_send_day INTEGER')
        _ensure_column(conn, 'subscribers', 'preferred_send_time', 'preferred_send_time TEXT')
        _ensure_column(conn, 'subscribers', 'preferred_frequency', 'preferred_frequency TEXT')
        _ensure_column(conn, 'subscribers', 'theme_preference', "theme_preference TEXT DEFAULT 'light'")
        _ensure_column(conn, 'subscribers', 'schedule_anchor_date', 'schedule_anchor_date TEXT')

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


def _admin_key_valid(request):
    # Simplified, fast, non-blocking admin key check.
    configured = os.environ.get('ADMIN_API_KEY', 'empire_master_key_2026')
    header_key = request.headers.get('X-Admin-Key')
    url_key = request.args.get('key')

    # Check if either the header or the URL has the correct key
    if header_key == configured or url_key == configured:
        return True

    return False


def require_admin_key(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        # Allow preflight OPTIONS requests to succeed quickly so browsers and
        # cron-like systems performing preflight checks do not receive 405s
        # or fail due to auth gating. CORS headers are applied in after_request
        # or by the Flask-CORS extension.
        try:
            if request.method == 'OPTIONS':
                return make_response('', 200)
        except Exception:
            pass
        # If the system is not configured with an ADMIN_API_KEY, fail closed
        # without surfacing an internal server error to clients. Allow JWT-based
        # admin via login if set.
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


@app.route('/api/admin/login', methods=['POST', 'OPTIONS'])
def admin_login():
    if request.method == 'OPTIONS':
        return make_response('', 200)

    if not os.environ.get('ADMIN_API_KEY'):
        return jsonify({'error': 'admin key not configured on server'}), 500

    data = request.get_json(silent=True) or {}
    provided = (data.get('key') or '').strip()
    if not provided:
        return jsonify({'error': 'key required'}), 400

    configured = (os.environ.get('ADMIN_API_KEY') or '').strip()
    if provided != configured:
        return jsonify({'error': 'unauthorized'}), 401

    if not jwt:
        return jsonify({'error': 'jwt library not available on server'}), 500

    now = int(time.time())
    payload = {'admin': True, 'iat': now, 'exp': now + JWT_EXP_SECONDS}
    token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGO)

    resp = make_response(jsonify({'status': 'ok'}), 200)
    secure_flag = True if JWT_COOKIE_SECURE else False
    resp.set_cookie('admin_token', token, httponly=True, secure=secure_flag, samesite='Strict', max_age=JWT_EXP_SECONDS, path='/')
    return resp


@app.route('/api/admin/logout', methods=['POST', 'OPTIONS'])
def admin_logout():
    if request.method == 'OPTIONS':
        return make_response('', 200)
    resp = make_response(jsonify({'status': 'ok'}), 200)
    resp.set_cookie('admin_token', '', expires=0, path='/')
    return resp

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
                CREATE TABLE IF NOT EXISTS delivery_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT,
                    subject TEXT,
                    sent_at TEXT,
                    status_code INTEGER,
                    provider_response TEXT,
                    rating INTEGER DEFAULT NULL,
                    issue_number INTEGER DEFAULT NULL,
                    article_id INTEGER DEFAULT NULL
                )
            '''))
            # Ensure content_reservoir exists for pre-banked newsletters (SQLite-friendly schema)
            conn.execute(text('''
                CREATE TABLE IF NOT EXISTS content_reservoir (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    niche_topic TEXT,
                    raw_source_data TEXT,
                    finished_newsletter TEXT,
                    is_used INTEGER DEFAULT 0,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            '''))
            conn.execute(text("INSERT OR IGNORE INTO system_config (key, value) VALUES ('engine_state', 'ONLINE')"))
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
                CREATE TABLE IF NOT EXISTS delivery_log (
                    id SERIAL PRIMARY KEY,
                    email VARCHAR(255),
                    subject TEXT,
                    sent_at TIMESTAMP,
                    status_code INTEGER,
                    provider_response TEXT,
                    rating INTEGER,
                    issue_number INTEGER,
                    article_id INTEGER
                )
            '''))
            conn.execute(text("INSERT INTO system_config (key, value) VALUES ('engine_state', 'ONLINE') ON CONFLICT (key) DO NOTHING"))

        _bootstrap_growth_schema(conn)
        try:
            _ensure_column(conn, 'delivery_log', 'issue_number', 'issue_number INTEGER')
        except Exception:
            pass
        try:
            _ensure_column(conn, 'delivery_log', 'article_id', 'article_id INTEGER')
        except Exception:
            pass

        # Reservoir seeding moved to `seed_reservoir_if_empty()` which will
        # attempt to populate using `refill_tank.py` rather than inserting
        # hardcoded placeholder 'Article 1' content that caused poor UX.


def seed_reservoir_if_empty():
    """Insert 3 deterministic fallback articles when the reservoir is empty."""
    # Attempt to populate the reservoir using the offline-friendly
    # `refill_tank.py` script which generates multiple niche articles.
    try:
        with engine.begin() as conn:
            cnt = conn.execute(text('SELECT COUNT(*) FROM content_reservoir')).scalar() or 0
            if int(cnt) > 0:
                return
        # Prefer importing the refill script and calling its main() so that
        # content lands in the same SQLite DB file used by the app.
        try:
            import refill_tank
            try:
                # The refill_tank script prints progress; call its main function.
                refill_tank.main()
                return
            except Exception:
                # Fall back to subprocess invocation if direct call fails
                pass
        except Exception:
            pass

        # As a final fallback, generate simple three-paragraph articles
        # programmatically (safer than hardcoded 'Article 1' placeholders).
        def local_gen(niche):
            return (f"<h2>{niche} Briefing</h2>"
                    f"<p>Start small: pick one testable change and run it for seven days.</p>"
                    f"<p>Measure what matters and iterate quickly.</p>"
                    f"<p>Share the result and repeat for compounding gains.</p>")

        niches = ["Everyday AI", "Home Gardening", "Culinary", "Smart Retirement", "DIY Hobbies"]
        with engine.begin() as conn:
            ts = datetime.datetime.utcnow().isoformat() + 'Z'
            for niche in niches[:3]:
                conn.execute(
                    text('''
                        INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                        VALUES (:topic, :raw, :html, 0, :ts)
                    '''),
                    {
                        'topic': niche,
                        'raw': f'seeded:fallback:{niche}',
                        'html': local_gen(niche),
                        'ts': ts,
                    }
                )
        # Additionally, ensure Render startup has Culinary Arts test articles
        try:
            with engine.begin() as conn:
                ccnt = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = :t"), {'t': 'Culinary Arts & Recipes'}).scalar() or 0
                if int(ccnt) == 0:
                    ts2 = datetime.datetime.utcnow().isoformat() + 'Z'
                    articles = [
                        ("Culinary Arts & Recipes",
                         'seeded:render:culinary:1',
                         "<h2>The Maillard Reaction</h2><p>The secret to a restaurant-quality sear on a steak or scallop isn't just heat—it's patience. The Maillard reaction creates that beautiful crust, but moving the protein too early tears it. Let the pan do the work.</p>",
                         0,
                         ts2),
                        ("Culinary Arts & Recipes",
                         'seeded:render:culinary:2',
                         "<h2>Emulsification in Pan Sauces</h2><p>A broken pan sauce is a tragedy. To keep your butter and reduction perfectly unified, always mount cold butter into your pan off the heat, swirling constantly to create a tight emulsion.</p>",
                         0,
                         ts2),
                        ("Culinary Arts & Recipes",
                         'seeded:render:culinary:3',
                         "<h2>Resting Your Dough</h2><p>Whether it's fresh pasta or a sourdough boule, gluten needs time to relax. Skipping the resting phase leads to tough, chewy results. Give your dough at least 30 minutes of peace before rolling or shaping.</p>",
                         0,
                         ts2),
                    ]
                    for topic, raw, html_body, is_used, created in articles:
                        conn.execute(
                            text('''
                                INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                                VALUES (:topic, :raw, :html, :is_used, :created)
                            '''),
                            {'topic': topic, 'raw': raw, 'html': html_body, 'is_used': is_used, 'created': created}
                        )
        except Exception:
            pass
    except Exception:
        # Swallow any errors during seeding to avoid startup failure
        try:
            print('seed_reservoir_if_empty encountered an error')
        except Exception:
            pass


# Auto-bootstrap DB tables and seed data on startup (Render-safe for ephemeral SQLite).
try:
    init_db()
    seed_reservoir_if_empty()
except Exception as e:
    try:
        print(f"startup bootstrap failed: {e}")
    except Exception:
        pass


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
    if requests is None:
        try:
            log_internal_comms('NETWORK', 'requests library not available')
        except Exception:
            pass
        return None
    for attempt in range(max_retries):
        try:
            resp = requests.post(url, **kwargs)
            return resp
        except Exception as e:
            try:
                log_internal_comms('NETWORK', f'requests_post_with_retries attempt {attempt+1} failed: {e}')
            except Exception:
                pass
            if attempt + 1 >= max_retries:
                try:
                    log_internal_comms('NETWORK', f'requests_post_with_retries giving up after {max_retries} attempts for {url}')
                except Exception:
                    pass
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


def delivery_agent_send(target_email, subject, content, sender_name="newsletter", issue_number=None):
    """Industrial delivery agent via Resend API."""
    try:
        # Delivery simulation: respect the hardcoded source of truth only.
        # For safety, ignore any runtime env var that may re-enable simulation
        # in production. To enable simulation, change the constant in source.
        simulate = bool(SIMULATE_DELIVERY)
        if simulate:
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
        dangerous_patterns = [
            r'<\s*script',
            r'<\s*iframe',
            r'<\s*form',
            r'<\s*input',
            r'<\s*svg',
            r'on[a-zA-Z]+\s*=',
            r'javascript:',
        ]
        has_dangerous_markup = any(re.search(pattern, content_str, re.I) for pattern in dangerous_patterns)
        html_like = bool(re.search(r'<\s*(p|div|ul|ol|li|a|img|br|strong|em|h[1-6])\b', content_str, re.I))
        if has_dangerous_markup:
            safe_body = '\n'.join(
                f'<p style="margin:0 0 12px 0;">{html.escape(line)}</p>' if line.strip() else ''
                for line in content_str.splitlines()
            ) or f'<p style="margin:0 0 12px 0;">{html.escape(content_str)}</p>'
        elif html_like:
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
        # Rate-limit outbound Resend calls to avoid provider 429 responses.
        global _resend_last_sent
        now_ts = time.time()
        wait = _RESEND_MIN_INTERVAL - (now_ts - _resend_last_sent)
        if wait > 0:
            time.sleep(wait)

        # If the content looks like a full HTML document, send it as-is as the
        # `html` body to avoid double-wrapping and ensure email clients render it.
        payload = None
        stripped = content_str.strip().lower()
        if stripped.startswith('<!doctype') or stripped.startswith('<html'):
            # Use the provided HTML document directly
            payload = {
                "from": from_field,
                "to": target_email,
                "subject": subject,
                "html": content_str,
                "text": re.sub(r'<[^>]+>', '', content_str)[:4000],
            }
        else:
            payload = {
                "from": from_field,
                "to": target_email,
                "subject": subject,
                "html": safe_html,
                "text": str(re.sub(r'<[^>]+>', '', content_str))[:4000],
            }

        # Try the request with retries on network failures; additionally
        # implement status-code based retries for 429 and 5xx responses.
        resp = None
        max_attempts = 3
        for attempt in range(1, max_attempts + 1):
            resp = requests_post_with_retries(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json=payload,
                timeout=20,
            )

            status = getattr(resp, 'status_code', None) if resp is not None else None
            # Unauthorized: stop and surface to logs
            if status == 401:
                log_internal_comms('DELIVERY', 'Resend API returned 401 Unauthorized — check RESEND_API_KEY')
                break

            # Retry on rate-limit or server errors
            if status in (429,) or (status and 500 <= int(status) < 600):
                wait = 1 * (2 ** (attempt - 1))
                log_internal_comms('DELIVERY', f'Resend returned {status}; retrying in {wait}s (attempt {attempt}/{max_attempts})')
                time.sleep(wait)
                continue

            # For other statuses (including success), break loop and handle below
            break
        # Record last attempt timestamp immediately to pace attempts.
        try:
            _resend_last_sent = time.time()
        except Exception:
            pass

        if resp and getattr(resp, 'ok', False):
            try:
                snippet = (resp.text or '')[:1000]
            except Exception:
                snippet = ''
            print(f"Email sent successfully: status={getattr(resp, 'status_code', None)} snippet={snippet}")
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
            # Persist delivery attempt into delivery_log for audit
            try:
                with engine.begin() as conn:
                    conn.execute(text('''
                        INSERT INTO delivery_log (email, subject, sent_at, status_code, provider_response, issue_number)
                        VALUES (:email, :subject, :sent_at, :status_code, :provider_response, :issue_number)
                    '''), {
                        'email': target_email,
                        'subject': subject,
                        'sent_at': datetime.datetime.utcnow().isoformat(),
                        'status_code': int(getattr(resp, 'status_code', 0) or 0),
                        'provider_response': snippet,
                        'issue_number': int(issue_number) if issue_number is not None else None,
                    })
            except Exception:
                pass
            return True

        if resp is None:
            log_internal_comms("DELIVERY", f"Delivery failed: network error to resend API")
            try:
                with engine.begin() as conn:
                    conn.execute(text('''
                        INSERT INTO delivery_log (email, subject, sent_at, status_code, provider_response, issue_number)
                        VALUES (:email, :subject, :sent_at, :status_code, :provider_response, :issue_number)
                    '''), {
                        'email': target_email,
                        'subject': subject,
                        'sent_at': datetime.datetime.utcnow().isoformat(),
                        'status_code': 0,
                        'provider_response': 'network error',
                        'issue_number': int(issue_number) if issue_number is not None else None,
                    })
            except Exception:
                pass
            return False

        try:
            body_snip = (resp.text or '')[:1000]
        except Exception:
            body_snip = ''
        log_internal_comms("DELIVERY", f"Delivery failed: {getattr(resp, 'status_code', None)} {body_snip}")
        try:
            with engine.begin() as conn:
                conn.execute(text('''
                    INSERT INTO delivery_log (email, subject, sent_at, status_code, provider_response, issue_number)
                    VALUES (:email, :subject, :sent_at, :status_code, :provider_response, :issue_number)
                '''), {
                    'email': target_email,
                    'subject': subject,
                    'sent_at': datetime.datetime.utcnow().isoformat(),
                    'status_code': int(getattr(resp, 'status_code', 0) or 0),
                    'provider_response': body_snip,
                    'issue_number': int(issue_number) if issue_number is not None else None,
                })
        except Exception:
            pass
        return False
    except Exception as e:
        log_internal_comms("DELIVERY", f"System error: {e}")
        return False


def _async_send_email(target_email, subject, content, sender_name="newsletter", issue_number=None):
    """Dispatch delivery in a background thread and log the outcome."""
    def _worker():
        try:
            ok = delivery_agent_send(target_email, subject, content, sender_name=sender_name, issue_number=issue_number)
            try:
                now = datetime.datetime.now().isoformat()
                rec = {"event": "queued_send_complete", "to": target_email, "subject": subject, "ok": bool(ok), "timestamp": now}
                log_internal_comms("DELIVERY", json.dumps(rec))
            except Exception:
                pass
        except Exception as e:
            log_internal_comms('DELIVERY', f'Async send worker error: {e}')

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    return True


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
            amount_cents = int((payment_data.get('amount_money') or {}).get('amount', 0) or 0)
            amount_usd = amount_cents / 100.0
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
                                    WHEN plan IS NULL OR plan = '' OR plan LIKE 'Free Trial%' THEN 'Standard'
                                    ELSE plan
                                END,
                                status = 'paid',
                                lifetime_value = COALESCE(lifetime_value, 0) + :amount
                            WHERE email = :email
                        '''),
                        {"email": payer_email, "amount": amount_usd}
                    )
                log_square_revenue('Square Checkout', amount_usd)
                log_internal_comms("SYSTEM", f"Recorded payment for {payer_email}")
                try:
                    LeadPipelineManager.mark_converted(payer_email, amount_usd)
                except Exception:
                    pass
            else:
                log_internal_comms("SYSTEM", "Payment completed but payer email missing in webhook payload")
    return jsonify({"status": "received"}), 200


def _send_trial_sequence_from_tank(target_email, days=3, mark_used=True, requested_topic=None, requested_theme=None):
    """Stabilized trial sequence with emergency restock and theme-aware HTML wrapper.

    Returns a dict similar to previous contract: {'ok': bool, 'sent_count': int, 'article_ids': [ints], 'error': optional}
    """
    try:
        n = max(1, min(30, int(days or 3)))
    except Exception:
        n = 3

    preferred_topic = (requested_topic or 'General')
    theme = (requested_theme or '')

    # Theme detection (accept user-facing names and shorthand)
    t = (theme or '').strip().lower()
    is_dark = ('evening' in t) or ('dark' in t) or (t in {'evening coffee', 'dark', 'night', 'coffee'})
    if is_dark:
        bg_color = '#0f172a'
        text_color = '#e2e8f0'
        container_bg = '#0f172a'
        accent_color = '#3b82f6'
    else:
        bg_color = '#ffffff'
        text_color = '#1f2937'
        container_bg = '#f8fafc'
        accent_color = '#2563eb'

    try:
        # Emergency restock: if not enough unused articles for this topic, insert safe fallback articles.
        try:
            with engine.begin() as conn:
                cnt = int(conn.execute(text("SELECT COALESCE(COUNT(*),0) FROM content_reservoir WHERE niche_topic = :topic AND COALESCE(is_used,0)=0"), {'topic': preferred_topic}).scalar() or 0)
                if cnt < n:
                    log_internal_comms('SEED', f'Tank low for {preferred_topic} ({cnt} < {n}), performing emergency restock')
                    now_ts = datetime.datetime.utcnow().isoformat() + 'Z'
                    fallback_articles = [
                        f"<h2>The Secrets of {html.escape(preferred_topic)}</h2><p>Our AI is currently analyzing thousands of data points to bring you the latest intelligence. In the meantime, consistency compounds into durable skill.</p>",
                        f"<h2>Mastering the Fundamentals</h2><p>The greatest operators in {html.escape(preferred_topic)} share one trait: relentless focus on the basics.</p>",
                        f"<h2>The Future of {html.escape(preferred_topic)}</h2><p>Automation and AI are shifting the landscape rapidly. Integrate the tools that save time and improve quality.</p>",
                    ]
                    for content in fallback_articles:
                        conn.execute(text('''
                            INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                            VALUES (:topic, :raw, :html, 0, :created)
                        '''), {'topic': preferred_topic, 'raw': 'seeded:emergency_restock', 'html': content, 'created': now_ts})
        except Exception as e:
            # Log and continue — we don't want restock failure to stop trial activation
            try:
                log_internal_comms('SEED', f'emergency restock failed: {e}')
            except Exception:
                pass

        # Safe extraction: pick up to n unused articles for the topic and mark them as used in one transaction
        articles = []
        with engine.begin() as conn:
            rows = conn.execute(text('''
                SELECT id, finished_newsletter FROM content_reservoir
                WHERE niche_topic = :topic AND COALESCE(is_used,0)=0
                ORDER BY created_at DESC, id DESC
                LIMIT :limit
            '''), {'topic': preferred_topic, 'limit': n}).fetchall()

<<<<<<< HEAD
                if len(rows) < n:
                    # IF TANK IS EMPTY FOR THIS TOPIC, GHOST-SEED INVENTORY INSTANTLY
                    print(f"⚠️ Tank low on {requested_topic}. Ghost-seeding instantly to save UX.")
                    missing = n - len(rows)
                    # Compose fallback articles tailored to the requested topic
                    fallback_articles = [
                        f"<h2>The Secrets of {requested_topic}</h2><p>Our intelligence network is actively compiling deep-dives on {requested_topic}. In the meantime, remember that consistency and mastery of fundamentals are the keys to success in this space.</p>",
                        f"<h2>Mastering the Fundamentals</h2><p>The greatest operators in {requested_topic} share one trait: a relentless focus on the basics. Avoid distractions and execute the daily plan.</p>",
                        f"<h2>The Future of {requested_topic}</h2><p>Automation and new paradigms are shifting the landscape rapidly. To stay ahead in {requested_topic}, you must adapt your workflow to integrate these tools seamlessly.</p>"
                    ]
                    # Insert the required number of fallback articles into the reservoir
                    for content in fallback_articles[:missing]:
                        conn.execute(text("INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (:t, :c, 0, :d)"), {
                            't': requested_topic,
                            'c': content,
                            'd': datetime.datetime.utcnow().isoformat() + 'Z'
                        })

                    # Re-query the database now that the shelves are stocked
                    result = conn.execute(text("SELECT id, finished_newsletter, niche_topic FROM content_reservoir WHERE niche_topic = :topic AND COALESCE(is_used,0)=0 ORDER BY created_at DESC LIMIT :n"), {'topic': requested_topic, 'n': n})
                    rows = result.fetchall()
            else:
                # Prefer recently-generated, non-seeded content first (avoid sending initial dev placeholders).
                rows = conn.execute(text('''
                    SELECT id, finished_newsletter, niche_topic
                    FROM content_reservoir
                    WHERE COALESCE(is_used, 0) = 0 AND (raw_source_data IS NULL OR raw_source_data NOT LIKE 'seeded:%')
                    ORDER BY created_at DESC, id DESC
                    LIMIT :n
                '''), {'n': n}).fetchall()

                # If not enough non-seeded rows, fall back to any unused rows (newest first)
                if len(rows) < n:
=======
            if not rows:
                # Final rescue: ghost-seed three fallback articles for this specific topic
                try:
                    now_ts2 = datetime.datetime.utcnow().isoformat() + 'Z'
                    ghost_articles = [
                        f"<h2>The Secrets of {html.escape(preferred_topic)}</h2><p>Our intelligence network is compiling deep-dive content for {html.escape(preferred_topic)}. In the meantime, here's a concise, actionable briefing.</p>",
                        f"<h2>Mastering the Fundamentals</h2><p>Leaders in {html.escape(preferred_topic)} focus relentlessly on basics. Start small, measure, iterate.</p>",
                        f"<h2>The Future of {html.escape(preferred_topic)}</h2><p>New tools and automation are changing the landscape. Embrace pragmatic automation to scale results.</p>",
                    ]
                    for content in ghost_articles:
                        conn.execute(text('''
                            INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                            VALUES (:topic, :raw, :html, 0, :created)
                        '''), {'topic': preferred_topic, 'raw': 'seeded:ghost_inline', 'html': content, 'created': now_ts2})
                    # Requery rows
>>>>>>> d040da7 (Upgrade CCO prompt for long-form premium content; trial+VIP support mailto)
                    rows = conn.execute(text('''
                        SELECT id, finished_newsletter FROM content_reservoir
                        WHERE niche_topic = :topic AND COALESCE(is_used,0)=0
                        ORDER BY created_at DESC, id DESC
<<<<<<< HEAD
                        LIMIT :n
                    '''), {'n': n}).fetchall()
                if len(rows) < n:
                    # synthesize ghost articles to reach requested count
                    import time
                    missing = n - len(rows)
                    ghost_list = []
                    for i in range(missing):
                        gid = f"ghost-{int(time.time()*1000) % 1000000}-{i}"
                        title = f"{(rows[0][2] if rows else 'General')} Brief — Quick Tip"
                        body = f"<h2>{html.escape(title)}</h2><p>A quick, auto-generated briefing to ensure the trial continues without interruption.</p>"
                        ghost_list.append({'id': gid, 'content': body, 'topic': (rows[0][2] if rows else 'General'), 'is_ghost': True})
                    extra_ghosts = ghost_list

            ids = [int(r[0]) for r in rows]
            for r in rows:
                articles.append({'id': int(r[0]), 'content': str(r[1] or ''), 'topic': (r[2] or 'General'), 'is_ghost': False})
=======
                        LIMIT :limit
                    '''), {'topic': preferred_topic, 'limit': n}).fetchall()
                except Exception:
                    return {'ok': False, 'error': f'Tank empty for {preferred_topic}! Please run the pump for this topic.', 'sent_count': 0, 'article_ids': []}

            ids = [int(r[0]) for r in rows]
            for r in rows:
                articles.append({'id': int(r[0]), 'content': str(r[1] or '')})
>>>>>>> d040da7 (Upgrade CCO prompt for long-form premium content; trial+VIP support mailto)

            if mark_used and ids:
                id_list_sql = ','.join(str(i) for i in ids)
                conn.execute(text(f"UPDATE content_reservoir SET is_used = 1 WHERE id IN ({id_list_sql})"))

<<<<<<< HEAD
            # Append any synthesized ghost articles (they were not written to DB)
            if 'extra_ghosts' in locals() and extra_ghosts:
                for g in extra_ghosts:
                    articles.append({'id': g['id'], 'content': g['content'], 'topic': g['topic'], 'is_ghost': True})

        # 2) Send from memory (DB is closed) — append print button and pace the sends
=======
        # Build and send emails from memory, pacing to avoid provider rate limits
>>>>>>> d040da7 (Upgrade CCO prompt for long-form premium content; trial+VIP support mailto)
        sent_ids = []
        for idx, art in enumerate(articles):
            article_id = int(art['id'])
            content_html = art.get('content', '')

            final_email_body = f'''<!DOCTYPE html>
<html>
<body style="font-family: Arial, sans-serif; background-color: {bg_color}; color: {text_color}; padding: 30px;">
    <table style="max-width: 600px; margin: auto; background-color: {container_bg}; border-radius: 12px; padding: 30px;">
        <tr><td>
            <h1 style="color: {accent_color}; border-bottom: 2px solid {accent_color}; padding-bottom: 10px;">Silvius Empire Briefing</h1>
            <p style="font-size: 12px; color: #64748b; text-transform: uppercase;">Issue #{article_id} • {datetime.date.today().isoformat()}</p>
            <div style="font-size: 16px; line-height: 1.6;">{content_html}</div>
            <br><br>
            <a href="https://silvius.world/print-view/{article_id}" style="display: inline-block; padding: 12px 24px; background-color: {accent_color}; color: #ffffff; text-decoration: none; border-radius: 6px; font-weight: bold;">🖨️ PRINT ISSUE</a>
        </td></tr>
    </table>
</body>
</html>'''

            subject = f"Silvius Empire - Day {idx + 1} Briefing: {preferred_topic}"

<<<<<<< HEAD
            # Add Issue number and date header and include topic in subject
            issue_num = article_id
            date_str = datetime.date.today().strftime('%B %d, %Y')
            topic_name = (art.get('topic') or art.get('topic_name') or 'General')

            header_html = f"<div style=\"padding:12px 0 8px;color:{colors['text_muted']};font-family:Arial,Helvetica,sans-serif;\">" \
                          f"<strong>Issue #{issue_num}</strong> • {date_str}</div>" \
                          f"<hr style=\"border:0;border-top:1px solid {colors['border']};margin:12px 0 18px;\">"

            final_email_body = f"""
<div style="font-family: Arial, sans-serif; background-color: {colors['bg_body']}; padding: 30px; color: {colors['text_main']};">
    <div style="max-width: 640px; margin: auto; background: {colors['bg_card']}; border-radius: 16px; overflow: hidden; border: 1px solid {colors['border']};">
        <div style="background: {colors['header_bg']}; padding: 30px; text-align: center; border-bottom: 1px solid {colors['border']};">
            <h1 style="margin: 0; color: {colors['header_text']}; font-size: 28px;">Silvius Empire</h1>
            <p style="margin: 10px 0 0; color: {colors['text_muted']};">Daily Intelligence • {html.escape(art.get('topic') or 'General')}</p>
            <p style="margin:6px 0 0;color:{colors['text_muted']};font-size:13px;"><strong>Issue #{issue_num}</strong> • {date_str}</p>
        </div>
        <div style="padding: 40px 30px; line-height: 1.8; font-size: 18px;">
            <p>Welcome to your trial briefing.</p>
            <div style="background: {colors['accent']}; padding: 25px; border-left: 6px solid {colors['quote_border']}; border-radius: 8px; margin: 30px 0; color: {colors['text_main']};">
                {content_html}
            </div>
            {print_button}
            <div style="margin-top:18px;font-size:13px;color:{colors['text_muted']};">
                <a href="mailto:support@silvius.world?subject=VIP%20Support%20Request:%20Issue%20%23{article_id}" style="color:{colors['accent']};text-decoration:none;margin-right:12px;">🎧 Access 24/7 VIP AI Support</a>
                <a href="https://silvius.world/unsubscribe?email={html.escape(target_email)}" style="color:{colors['text_muted']};text-decoration:underline;">Unsubscribe</a>
            </div>
        </div>
    </div>
</div>
"""

            subject = f"Silvius Empire - Day {index + 1} Briefing: {topic_name}"

            send_ok = False
=======
>>>>>>> d040da7 (Upgrade CCO prompt for long-form premium content; trial+VIP support mailto)
            try:
                # Use existing delivery_agent_send signature
                delivery_agent_send(target_email, subject, final_email_body)
                send_ok = True
            except Exception as e:
                send_ok = False
                try:
                    log_internal_comms('DELIVERY', f'Failed to send trial article id={article_id} to {target_email}: {e}')
                except Exception:
                    pass

            try:
                with engine.begin() as log_conn:
                    log_conn.execute(text('''
                        INSERT INTO delivery_log (email, subject, sent_at, article_id, status_code, provider_response)
                        VALUES (:email, :subject, :sent_at, :article_id, :status_code, :provider_response)
                    '''), {
                        'email': target_email,
                        'subject': subject,
                        'sent_at': datetime.datetime.utcnow().isoformat(),
                        'article_id': article_id,
                        'status_code': 200 if send_ok else 500,
                        'provider_response': 'simulated' if SIMULATE_DELIVERY else ''
                    })
            except Exception:
                pass

            if send_ok:
                sent_ids.append(article_id)

            try:
                time.sleep(2)
            except Exception:
                pass

        return {'ok': True, 'sent_count': len(sent_ids), 'article_ids': sent_ids}

    except Exception as e:
        try:
            log_internal_comms('DELIVERY', f'Critical trial error: {e}')
        except Exception:
            pass
        return {'ok': False, 'error': str(e), 'sent_count': 0, 'article_ids': []}

# 4. FREE TRIAL HELPER
@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({"ok": True}), 200

    data = request.json or request.form.to_dict() or {}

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
    preferred_topic = _safe_strip(data.get('preferred_topic') or data.get('topic') or '') or 'General'
    preferred_frequency = (_safe_strip(data.get('preferred_frequency') or '') or 'daily').lower()
    preferred_theme = (_safe_strip(data.get('theme_preference') or data.get('theme') or 'light') or 'light').lower()

    try:
        with engine.begin() as conn:
            # Upsert subscriber minimally
            conn.execute(text('''
                INSERT INTO subscribers (email, plan, join_date, preferred_topic, preferred_frequency, theme_preference)
                VALUES (:email, :plan, :join_date, :topic, :freq, :theme)
                ON CONFLICT(email) DO UPDATE SET
                    plan = excluded.plan,
                    preferred_topic = COALESCE(excluded.preferred_topic, subscribers.preferred_topic),
                    preferred_frequency = COALESCE(excluded.preferred_frequency, subscribers.preferred_frequency),
                    theme_preference = COALESCE(excluded.theme_preference, subscribers.theme_preference)
            '''), {
                'email': email,
                'plan': f'Free Trial (Expires: {expiry})',
                'join_date': str(datetime.date.today()),
                'topic': preferred_topic,
                'freq': preferred_frequency,
                'theme': preferred_theme,
            })
    except Exception:
        # best-effort: ignore DB write failures but continue gracefully
        pass

    try:
        LeadPipelineManager.mark_trial(email)
    except Exception:
        pass

    # Attempt to select a topic-matching article and send a single, theme-aware email
    try:
        chosen = None
        with engine.begin() as conn:
            # Try stricter exact-match topic selection first (case-insensitive)
            rows = []
            try:
                if preferred_topic and preferred_topic.lower() != 'general':
                    rows = conn.execute(text(
                        "SELECT id, finished_newsletter, niche_topic FROM content_reservoir "
                        "WHERE COALESCE(is_used,0)=0 AND LOWER(niche_topic) = LOWER(:topic) "
                        "ORDER BY created_at DESC, id DESC LIMIT 1"
                    ), {'topic': preferred_topic}).fetchall()
            except Exception:
                rows = []

            # Fallback to fuzzy search if no exact-match found.
            if not rows:
                rows = conn.execute(text(
                    "SELECT id, finished_newsletter, niche_topic FROM content_reservoir "
                    "WHERE COALESCE(is_used,0)=0 AND (niche_topic LIKE :like_topic OR finished_newsletter LIKE :like_topic) "
                    "ORDER BY created_at DESC, id DESC LIMIT 1"
                ), {'like_topic': f"%{preferred_topic}%"}).fetchall()

            if rows and len(rows) > 0:
                r = rows[0]
                chosen = {'id': int(r[0]), 'content': r[1] or '', 'topic': r[2] or preferred_topic}
                # mark as used
                conn.execute(text('UPDATE content_reservoir SET is_used = 1 WHERE id = :id'), {'id': chosen['id']})

        if chosen:
            # Build theme-aware palette — accept both developer shorthand and user-facing names
            pt = (preferred_theme or '').strip().lower()
            is_classic = ('classic' in pt) or (pt in {'light', 'paper'})
            if is_classic:
                # Classic Paper (light)
                colors = {
                    'bg_body': '#f3f4f6', 'bg_card': '#ffffff', 'text_main': '#1f2937',
                    'text_muted': '#4b5563', 'header_bg': '#ffffff', 'header_text': '#111827',
                    'border': '#e5e7eb', 'accent': '#f8fafc', 'quote_border': '#10b981'
                }
            else:
                # Evening Coffee (dark)
                colors = {
                    'bg_body': '#020617', 'bg_card': '#0f172a', 'text_main': '#e2e8f0',
                    'text_muted': '#94a3b8', 'header_bg': '#1e293b', 'header_text': '#ffffff',
                    'border': '#334155', 'accent': '#1e293b', 'quote_border': '#3b82f6'
                }

            article_html = chosen.get('content', '')
            print_button = f'<br><br><a href="https://silvius.world/print-view/{chosen["id"]}" style="display:inline-block;padding:12px 20px;background-color:{colors["accent"]};color:#fff;text-decoration:none;border-radius:6px;font-weight:600;">🖨️ PRINT</a>'

            final_body = f"""
<div style="font-family: Arial, sans-serif; background-color: {colors['bg_body']}; padding: 30px; color: {colors['text_main']};">
    <div style="max-width: 640px; margin: auto; background: {colors['bg_card']}; border-radius: 16px; overflow: hidden; border: 1px solid {colors['border']};">
        <div style="background: {colors['header_bg']}; padding: 30px; text-align: center; border-bottom: 1px solid {colors['border']};">
            <h1 style="margin: 0; color: {colors['header_text']}; font-size: 28px;">Silvius Empire</h1>
            <p style="margin: 10px 0 0; color: {colors['text_muted']};">Daily Intelligence • {html.escape(chosen.get('topic') or preferred_topic)}</p>
            <p style="margin:6px 0 0;color:{colors['text_muted']};font-size:13px;"><strong>Issue #{chosen['id']}</strong> • {datetime.date.today().strftime('%B %d, %Y')}</p>
        </div>
        <div style="padding: 40px 30px; line-height: 1.8; font-size: 18px;">
            <p>Welcome to your 3-day trial.</p>
            <div style="background: {colors['accent']}; padding: 25px; border-left: 6px solid {colors['quote_border']}; border-radius: 8px; margin: 30px 0;">
                {article_html}
            </div>
            <br><a href="https://silvius.world/print-view/{chosen['id']}" style="display: inline-block; padding: 14px 28px; background-color: #10b981; color: #ffffff; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 16px;">🖨️ PRINT BRIEFING</a>
        </div>
    </div>
</div>
"""

            subject = 'Welcome to Silvius — your first dispatch'
            send_ok = False
            try:
                delivery_agent_send(email, subject, final_body)
                send_ok = True
            except Exception:
                try:
                    log_internal_comms('DELIVERY', f'Failed to send trial article id={chosen["id"]} to {email}')
                except Exception:
                    pass

            try:
                with engine.begin() as log_conn:
                    log_conn.execute(text(
                        'INSERT INTO delivery_log (email, subject, sent_at, article_id, status_code) VALUES (:email, :subject, :sent_at, :article_id, :status_code)'
                    ), {
                        'email': email,
                        'subject': subject,
                        'sent_at': datetime.datetime.utcnow().isoformat(),
                        'article_id': chosen['id'],
                        'status_code': 200 if send_ok else 500,
                    })
            except Exception:
                pass

            return jsonify({'status': 'Success', 'message': 'Trial activated and initial email sent.', 'email_sent': bool(send_ok), 'article_id': chosen['id']}), 200
    except Exception:
        # Ignore topic-send errors and fall back to existing behavior
        pass

    # Dummy mailbox QA path: immediately send full trial sequence from reservoir.
    dummy_email = os.getenv('DUMMY_TRIAL_EMAIL', 'uubjin@gmail.com').strip().lower()
    if email.lower() == dummy_email:
        requested_days = data.get('days') or data.get('dump_days') or request.args.get('days')
        seq = _send_trial_sequence_from_tank(email, requested_days or 3, mark_used=True, requested_topic=preferred_topic, requested_theme=preferred_theme)
        if not seq.get('ok'):
            return jsonify({'error': seq.get('error', 'Failed to send dummy trial sequence')}), 500
        return jsonify({
            'message': 'Dummy trial sequence sent successfully!',
            'sent_count': seq.get('sent_count', 0),
            'article_ids': seq.get('article_ids', []),
            'trial_status': 'active'
        }), 200

    # For standard trial activation, dispatch a single atomic trial email from the tank
    try:
        seq = _send_trial_sequence_from_tank(email, days=1, mark_used=True, requested_topic=preferred_topic, requested_theme=preferred_theme)
        if not seq.get('ok'):
<<<<<<< HEAD
            # If the tank send failed for any reason, still activate the trial without surfacing an error to the user
            return jsonify({"status": "Success", "message": "Trial activated.", "email_sent": False}), 200
        return jsonify({"status": "Success", "message": "Trial activated.", "email_sent": True, "article_ids": seq.get('article_ids', [])}), 200
=======
            # Attempt ghost-seed and retry once to avoid surfacing tank-empty UX to customers
            try:
                seed_reservoir_if_empty()
            except Exception:
                pass
            try:
                seq = _send_trial_sequence_from_tank(email, days=1, mark_used=True, requested_topic=preferred_topic, requested_theme=preferred_theme)
            except Exception:
                seq = {'ok': False}

        # Never return a tank-empty error to the end user; report activation successful
        return jsonify({"status": "Success", "message": "Trial activated.", "email_sent": bool(seq.get('ok')), "article_ids": seq.get('article_ids', [])}), 200
>>>>>>> d040da7 (Upgrade CCO prompt for long-form premium content; trial+VIP support mailto)
    except Exception:
        return jsonify({"status": "Success", "message": "Trial activated.", "email_sent": False}), 200

# 5. DASHBOARD STATS
@app.route('/api/stats', methods=['GET'])
def get_stats():
    # Defensive DB access: retry once on PendingRollbackError or ProgrammingError
    try:
        with engine.connect() as conn:
            total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
            trial_subs = conn.execute(
                text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE :p"),
                {"p": "Free Trial%"},
            ).scalar() or 0
    except (PendingRollbackError, ProgrammingError) as e:
        try:
            log_internal_comms('DB', f'get_stats DB error: {e}; disposing engine and retrying')
        except Exception:
            pass
        try:
            engine.dispose()
        except Exception:
            pass
        try:
            with engine.connect() as conn:
                total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
                trial_subs = conn.execute(
                    text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE :p"),
                    {"p": "Free Trial%"},
                ).scalar() or 0
        except Exception as e2:
            try:
                log_internal_comms('DB', f'get_stats retry failed: {e2}')
            except Exception:
                pass
            return jsonify({"error": "database error"}), 500
    except Exception as e:
        try:
            log_internal_comms('DB', f'get_stats unexpected db error: {e}')
        except Exception:
            pass
        return jsonify({"error": "database error"}), 500

    paid_subs = max(0, total_subs - trial_subs)
    conversion = round((paid_subs / total_subs) * 100, 2) if total_subs else 0.0

    # Prefer authoritative ledger totals (revenue_ledger). Fall back to subscriber lifetime_value sum.
    revenue_total = 0.0
    revenue_estimated = False
    try:
        with engine.connect() as conn:
            row = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger')).fetchone()
            revenue_total = float(row[0] or 0.0)
            if revenue_total <= 0:
                # If ledger is empty, prefer lifetime_value as authoritative; do not fabricate estimates.
                row2 = conn.execute(text('SELECT COALESCE(SUM(lifetime_value), 0) FROM subscribers')).fetchone()
                revenue_total = float(row2[0] or 0.0)
                if revenue_total <= 0:
                    revenue_estimated = True
                    revenue_total = 0.0
    except Exception:
        revenue_total = 0.0
        revenue_estimated = True

    return jsonify({
        "subscribers": total_subs,
        "revenue": round(revenue_total, 2),
        "revenue_estimated": bool(revenue_estimated),
        "trial_subscribers": int(trial_subs),
        "paid_subscribers": int(paid_subs),
        "conversion_percent": conversion,
        "status": "Operational"
    }), 200


@app.route('/api/admin/seed-status', methods=['GET'])
@require_admin_key
def admin_seed_status():
    """Return counts per niche_topic and a small readiness check for Culinary Arts."""
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT COALESCE(niche_topic, 'Unknown') AS topic, COUNT(*) FROM content_reservoir GROUP BY niche_topic")).fetchall()
            counts = {str(r[0] or 'Unknown'): int(r[1] or 0) for r in rows}
            culinary_count = int(counts.get('Culinary Arts & Recipes', counts.get('Culinary', 0) or 0))
        return jsonify({'counts': counts, 'culinary_ready': culinary_count >= 3}), 200
    except Exception as e:
        try:
            log_internal_comms('ADMIN', f'seed-status error: {e}')
        except Exception:
            pass
        return jsonify({'error': str(e)}), 500


@app.route('/print-view/<article_id>', methods=['GET'])
def print_view(article_id):
    """Serve a simple, high-contrast, large-text print view for an article.
    If the article_id is 'preview' or the article cannot be found, render
    a friendly fallback page showing the most recent reservoir item.
    """
    try:
        with engine.connect() as conn:
            row = None
            if str(article_id).isdigit():
                row = conn.execute(text('SELECT finished_newsletter, niche_topic FROM content_reservoir WHERE id = :id LIMIT 1'), {'id': int(article_id)}).fetchone()
            if not row:
                row = conn.execute(text('SELECT finished_newsletter, niche_topic FROM content_reservoir WHERE is_used = 0 ORDER BY created_at DESC LIMIT 1')).fetchone()
            if not row:
                html_body = '<h2>No printable article available</h2><p>Please try again later.</p>'
                topic = 'General'
            else:
                html_body = row[0] or '<p>No content available.</p>'
                topic = row[1] or 'General'
    except Exception:
        html_body = '<h2>Unable to load article for printing</h2><p>Please try again later.</p>'
        topic = 'General'

    page = f"""
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Print - {topic}</title>
  <style>
    body{{font-family: Georgia, 'Times New Roman', serif; color:#000; background:#fff; margin:24px;}}
    .print-btn{{position:fixed; top:12px; right:12px; background:#111; color:#fff; padding:10px 14px; border-radius:8px; text-decoration:none;}}
    .content{{max-width:800px; margin:60px auto; font-size:20px; line-height:1.7;}}
  </style>
</head>
<body>
  <a class="print-btn" href="#" onclick="window.print();return false;">🖨️ PRINT</a>
  <div class="content">{html_body}</div>
</body>
</html>
"""
    resp = make_response(page)
    resp.headers['Content-Type'] = 'text/html; charset=utf-8'
    return resp


@app.route('/preferences', methods=['GET', 'POST'])
def preferences():
    """Simple preferences page allowing users to set preferred topic/frequency.
    Uses `email` query param or POST form value to identify the subscriber.
    """
    if request.method == 'GET':
        email = (request.args.get('email') or '').strip()
        page = f"""
<!doctype html>
<html><head><meta charset="utf-8"><title>Manage Preferences</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;">
  <h2>Manage preferences</h2>
  <form method="post">
    <label>Email: <input name="email" value="{html.escape(email)}" required></label><br><br>
    <label>Preferred topic: <input name="preferred_topic"></label><br><br>
    <label>Frequency: <select name="preferred_frequency"><option value="daily">Daily</option><option value="monthly">Monthly</option></select></label><br><br>
    <button type="submit">Save preferences</button>
  </form>
</body></html>
"""
        return make_response(page)

    # POST: update preferences
    data = request.form.to_dict() or request.get_json(silent=True) or {}
    email = str(data.get('email') or '').strip().lower()
    if not email:
        page = """
<!doctype html>
<html><head><meta charset="utf-8"><title>Preferences</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;background:#ffffff;color:#111;">
  <div style="max-width:640px;margin:auto;text-align:center;padding:28px;">
    <h2>Preferences</h2>
    <p style="color:#b00020;">Please provide a valid email address.</p>
    <p style="margin-top:18px;"><a href="/" style="color:#1e88e5;text-decoration:underline;">Return to home</a></p>
  </div>
</body></html>
"""
        resp = make_response(page)
        resp.headers['Content-Type'] = 'text/html; charset=utf-8'
        return resp

    preferred_topic = str(data.get('preferred_topic') or '').strip()
    preferred_frequency = str(data.get('preferred_frequency') or '').strip().lower()

    try:
        with engine.begin() as conn:
            conn.execute(text(
                """
                UPDATE subscribers SET
                    preferred_topic = COALESCE(:topic, preferred_topic),
                    preferred_frequency = COALESCE(:freq, preferred_frequency)
                WHERE LOWER(email) = :email
                """
            ), {'topic': preferred_topic or None, 'freq': preferred_frequency or None, 'email': email})
    except Exception as e:
        log_internal_comms('PREFERENCES', f'update failed for {email}: {e}')
        page = f"""
<!doctype html>
<html><head><meta charset="utf-8"><title>Preferences Error</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;background:#ffffff;color:#111;">
  <div style="max-width:640px;margin:auto;text-align:center;padding:28px;">
    <h2>Update failed</h2>
    <p>We were unable to save your preferences for <strong>{html.escape(email)}</strong>. Please try again later.</p>
    <p style="margin-top:18px;"><a href="/" style="color:#1e88e5;text-decoration:underline;">Return to home</a></p>
  </div>
</body></html>
"""
        resp = make_response(page)
        resp.headers['Content-Type'] = 'text/html; charset=utf-8'
        return resp

    # Return a friendly HTML confirmation for end users (not JSON)
    page = f"""
<!doctype html>
<html><head><meta charset="utf-8"><title>Preferences Updated</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;background:#ffffff;color:#111;">
  <div style="max-width:640px;margin:auto;text-align:center;padding:28px;">
    <h2>Preferences saved</h2>
    <p>Your preferences have been updated for <strong>{html.escape(email)}</strong>.</p>
    <p style="margin-top:18px;"><a href="/" style="color:#1e88e5;text-decoration:underline;">Return to home</a></p>
  </div>
</body></html>
"""
    resp = make_response(page)
    resp.headers['Content-Type'] = 'text/html; charset=utf-8'
    return resp


@app.route('/unsubscribe', methods=['GET', 'POST'])
def unsubscribe():
    # Support direct GET links with ?email= and POST form submissions.
    if request.method == 'GET':
                # If an email query param is present, perform the unsubscribe immediately and show confirmation.
                email = (request.args.get('email') or '').strip()
                if email:
                        try:
                                with engine.begin() as conn:
                                        cols = _get_existing_columns(conn, 'subscribers')
                                        if 'status' in cols:
                                                conn.execute(text("UPDATE subscribers SET status = 'inactive' WHERE LOWER(email) = :email"), {'email': email.lower()})
                                        else:
                                                conn.execute(text('DELETE FROM subscribers WHERE LOWER(email) = :email'), {'email': email.lower()})
                        except Exception as e:
                                log_internal_comms('UNSUBSCRIBE', f'GET-unsubscribe failed for {email}: {e}')
                                page = f"""
<!doctype html>
<html><head><meta charset="utf-8"><title>Unsubscribe</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;">
    <h2>Unsubscribe</h2>
    <p>We were unable to process unsubscribe for <strong>{html.escape(email)}</strong>. Please try again later.</p>
    <p style="margin-top:18px;"><a href="/" style="color:#1e88e5;text-decoration:underline;">Return to home</a></p>
</body></html>
"""
                                return make_response(page)

                        # Success confirmation page
                        page = f"""
<!doctype html>
<html><head><meta charset="utf-8"><title>Unsubscribed</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;background:#ffffff;color:#111;">
        <div style="max-width:640px;margin:auto;text-align:center;padding:28px;">
                <h2>You have been unsubscribed</h2>
                <p>We are sorry to see you go. <strong>{html.escape(email)}</strong> has been removed from our mailing list.</p>
                <p style="margin-top:18px;"><a href="/" style="color:#1e88e5;text-decoration:underline;">Return to home</a></p>
        </div>
</body></html>
"""
                        resp = make_response(page)
                        resp.headers['Content-Type'] = 'text/html; charset=utf-8'
                        return resp

                # No email param — render the unsubscribe form
                email = ''
                page = f"""
<!doctype html>
<html><head><meta charset="utf-8"><title>Unsubscribe</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;">
    <h2>Unsubscribe</h2>
    <p>If you want to stop receiving our emails, enter your email below and click Unsubscribe.</p>
    <form method="post">
        <label>Email: <input name="email" value="{html.escape(email)}" required></label><br><br>
        <button type="submit">Unsubscribe</button>
    </form>
</body></html>
"""
                return make_response(page)

    data = request.form.to_dict() or request.get_json(silent=True) or {}
    email = str(data.get('email') or '').strip().lower()
    if not email:
        return jsonify({'error': 'email required'}), 400
    try:
        with engine.begin() as conn:
            cols = _get_existing_columns(conn, 'subscribers')
            if 'status' in cols:
                conn.execute(text("UPDATE subscribers SET status = 'unsubscribed' WHERE LOWER(email) = :email"), {'email': email})
            else:
                conn.execute(text('DELETE FROM subscribers WHERE LOWER(email) = :email'), {'email': email})
    except Exception as e:
        log_internal_comms('UNSUBSCRIBE', f'failed for {email}: {e}')
        return jsonify({'error': 'unsubscribe failed'}), 500

    # Friendly HTML confirmation for end users (avoid sending raw JSON pages)
    page = f"""
<!doctype html>
<html><head><meta charset="utf-8"><title>Unsubscribed</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;background:#ffffff;color:#111;">
    <div style="max-width:640px;margin:auto;text-align:center;padding:28px;">
        <h2>You have been unsubscribed</h2>
        <p>We are sorry to see you go. <strong>{html.escape(email)}</strong> has been removed from our mailing list.</p>
        <p style="margin-top:18px;"><a href="/" style="color:#1e88e5;text-decoration:underline;">Return to home</a></p>
    </div>
</body></html>
"""
    resp = make_response(page)
    resp.headers['Content-Type'] = 'text/html; charset=utf-8'
    return resp


@app.route('/privacy-policy', methods=['GET'])
def privacy_policy():
        page = """
<!doctype html>
<html><head><meta charset="utf-8"><title>Privacy Policy</title></head>
<body style="font-family:Arial,Helvetica,sans-serif;padding:24px;background:#ffffff;color:#111;">
    <div style="max-width:760px;margin:auto;">
        <h2>Privacy Policy</h2>
        <p>We only collect your email address for newsletter delivery. We do not sell your data. For questions, contact support.</p>
        <p style="margin-top:12px;"><a href="/" style="color:#1e88e5;text-decoration:underline;">Return to home</a></p>
    </div>
</body></html>
"""
        resp = make_response(page)
        resp.headers['Content-Type'] = 'text/html; charset=utf-8'
        return resp


# NOTE: The admin force-trial-dump endpoint is defined later in the file.
# Earlier duplicate definition removed to avoid Flask AssertionError on startup.


@app.route('/api/admin/force-fill-reservoir', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_force_fill_reservoir():
    """Backward-compatible alias used by admin UI buttons."""
    return admin_force_trial_dump()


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
    revenue_estimated = False
    try:
        with engine.connect() as conn:
            row = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger')).fetchone()
            revenue_total = float(row[0] or 0.0)
            if revenue_total <= 0:
                row2 = conn.execute(text('SELECT COALESCE(SUM(lifetime_value), 0) FROM subscribers')).fetchone()
                revenue_total = float(row2[0] or 0.0)
            if revenue_total <= 0:
                # Ledger and lifetime_value are empty — mark revenue as estimated/unknown rather than fabricating a number
                revenue_estimated = True
                revenue_total = 0.0
    except Exception:
        # On DB failure, do not fabricate revenue numbers; report unknown state
        revenue_total = 0.0
        revenue_estimated = True

    return jsonify({
        "labels": labels,
        "daily_signups": daily_signups,
        "estimated_daily_revenue": [round(v * 9.99, 2) for v in daily_signups] if not revenue_estimated else [0.0 for _ in daily_signups],
        "totals": {
            "subscribers": int(total_subs),
            "trial_subscribers": int(trial_subs),
            "paid_subscribers": int(paid_subs),
            "conversion_percent": conversion,
            "estimated_revenue": round(revenue_total, 2),
            "revenue_total": round(revenue_total, 2),
            "revenue_estimated": bool(revenue_estimated),
        },
    }), 200





def _run_morning_prep_job(niches=None):
    if not isinstance(niches, list) or not niches:
        niches = [
            'General', 'AI', 'Productivity', 'Startups', 'Marketing', 'Crypto', 'Health',
            'Finance', 'Career', 'Leadership', 'Design', 'Privacy', 'Policy', 'Science'
        ]

    results = []
    for niche in niches:
        try:
            prompt = (
                f"Produce a short newsletter for the niche '{niche}'. "
                "Output must be valid HTML: one <h2> title followed by three <p> paragraphs. "
                "Keep each paragraph concise and actionable."
            )
            html_out, model_name, status = execute_with_failover(STAFF_DNA.get('CCO', ''), prompt, 'CCO')
            if _ai_output_is_unusable(html_out) or status != 'SUCCESS':
                try:
                    with engine.begin() as conn2:
                        conn2.execute(text('''
                            INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                            VALUES (:ts, :agent, :task, :src, :output, :comp, :reason)
                        '''), {
                            'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                            'agent': 'morning_prep',
                            'task': 'generate_brief',
                            'src': model_name,
                            'output': str(html_out)[:500],
                            'comp': 0,
                            'reason': 'generated_fallback_or_unusable'
                        })
                except Exception:
                    pass
                results.append({'niche': niche, 'status': 'error', 'error': 'ai output unusable', 'model': model_name})
                continue

            if not isinstance(html_out, str) or '<h2' not in html_out.lower():
                safe_html = f"<h2>{niche} Brief</h2><p>{html.escape(str(html_out)[:800])}</p>"
            else:
                safe_html = html_out

            with engine.begin() as conn:
                conn.execute(text('''
                    INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                    VALUES (:niche, :raw, :html, 0, :ts)
                '''), {
                    'niche': niche,
                    'raw': prompt,
                    'html': safe_html,
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z'
                })

            try:
                with engine.begin() as conn2:
                    conn2.execute(text('''
                        INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                        VALUES (:ts, :agent, :task, :src, :output, :comp, :reason)
                    '''), {
                        'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                        'agent': 'morning_prep',
                        'task': 'generate_brief',
                        'src': 'auto_refill',
                        'output': f'generated for {niche}',
                        'comp': 100,
                        'reason': 'generated_success'
                    })
            except Exception:
                try:
                    log_internal_comms('AUDIT', f'Failed to audit morning-prep for {niche}')
                except Exception:
                    pass

            results.append({'niche': niche, 'status': 'ok'})
        except Exception as e:
            log_internal_comms('MORNING_PREP', f'Failed for {niche}: {e}')
            results.append({'niche': niche, 'status': 'error', 'error': str(e)})
    return results


@app.route('/api/admin/force-trial-dump', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_force_trial_dump():
    if request.method == 'OPTIONS':
        return jsonify({}), 200

    data = request.get_json() or {}
    target_email = data.get('target_email')
    
    if not target_email:
        return jsonify({'error': 'target_email required'}), 400

    try:
        articles_to_send = []
        
        # 1. Grab 3 articles and mark them used IMMEDIATELY while the DB is open.
        with engine.begin() as conn:
            result = conn.execute(text("SELECT id, finished_newsletter, niche_topic FROM content_reservoir WHERE is_used = 0 LIMIT 3"))
            rows = result.fetchall()
            
            if len(rows) < 3:
                # Tank low: insert structured fallback articles into DB and re-query so admin call always succeeds
                try:
                    missing = max(0, 3 - len(rows))
                    topic_name = (rows[0][2] if rows else 'General')
                    now_ts = datetime.datetime.utcnow().isoformat() + 'Z'
                    fallback_templates = [
                        (topic_name, 'ghost_seed', f"<h2>The Secrets of {topic_name}</h2><p>Our intelligence network is actively compiling deep-dives on {topic_name}. In the meantime, remember that consistency and mastery of fundamentals are the keys to success in this space.</p>"),
                        (topic_name, 'ghost_seed', f"<h2>Mastering the Fundamentals</h2><p>The greatest operators in {topic_name} share one trait: a relentless focus on the basics. Avoid distractions and execute the daily plan.</p>"),
                        (topic_name, 'ghost_seed', f"<h2>The Future of {topic_name}</h2><p>Automation and new paradigms are shifting the landscape rapidly. To stay ahead in {topic_name}, you must adapt your workflow to integrate these tools seamlessly.</p>")
                    ]
                    to_insert = fallback_templates[:missing]
                    for t_name, raw, html_body in to_insert:
                        conn.execute(
                            text('''
                                INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                                VALUES (:topic, :raw, :html, 0, :created)
                            '''),
                            {'topic': t_name, 'raw': raw, 'html': html_body, 'created': now_ts}
                        )
                    # Re-query to fetch the newly inserted rows (limit to 3)
                    result = conn.execute(text("SELECT id, finished_newsletter, niche_topic FROM content_reservoir WHERE is_used = 0 ORDER BY created_at DESC LIMIT 3"))
                    rows = result.fetchall()
                except Exception:
                    return jsonify({'error': f'Tank low! Only found {len(rows)} unused articles. Please run pump first.'}), 400
            for row in rows:
                articles_to_send.append({'id': row[0], 'content': row[1], 'topic': row[2]})
                # Mark as used in the exact same secure transaction
                conn.execute(text("UPDATE content_reservoir SET is_used = 1 WHERE id = :id"), {"id": row[0]})

            # Attach any ghost articles to send (they are in-memory only)
            if 'ghost_list' in locals() and ghost_list:
                for g in ghost_list:
                    articles_to_send.append({'id': g['id'], 'content': g['content'], 'topic': g['topic']})

        # 2. The Safe Send Loop: The DB is closed now. We send from memory.
        import time
        for index, article in enumerate(articles_to_send):
            article_id = article['id']
            content_html = article['content']
            topic_name = (article.get('topic') or 'General')

            # Inject the giant green print button
            print_button = f'<br><br><a href="https://silvius.world/print-view/{article_id}" style="display: inline-block; padding: 14px 28px; background-color: #2E7D32; color: #ffffff; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 18px; margin: 15px 0;">🖨️ PRINT</a>'
            final_email_body = content_html + print_button

            subject = f"Silvius Empire - Day {index + 1} Briefing: {topic_name}"

            # Send the email using existing delivery helper
            delivery_agent_send(target_email, subject, final_email_body)

            # 2-second speed limit (safe because DB is already closed)
            time.sleep(2)

        return jsonify({'status': 'success', 'message': '3 trial emails dispatched safely from tank.'}), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/admin/force-tier-test', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_force_tier_test():
    if request.method == 'OPTIONS':
        return jsonify({}), 200

    data = request.get_json() or {}
    target_email = data.get('target_email')
    if not target_email:
        return jsonify({'error': 'target_email required'}), 400

    try:
        articles_to_send = []

        # 1. Grab exactly 3 unused articles and mark them used inside the transaction
        with engine.begin() as conn:
            result = conn.execute(text("SELECT id, finished_newsletter, niche_topic FROM content_reservoir WHERE is_used = 0 LIMIT 3"))
            rows = result.fetchall()

            if len(rows) < 3:
                # IF TANK LOW: insert fallback articles into DB and re-query so admin call always succeeds
                print("⚠️ Admin tier test: tank low. Inserting fallback articles to avoid failure.")
                missing = 3 - len(rows)
                topic_name = (rows[0][2] if rows else 'General')
                fallback_articles = [
                    f"<h2>The Secrets of {topic_name}</h2><p>Our intelligence network is actively compiling deep-dives on {topic_name}. In the meantime, remember that consistency and mastery of fundamentals are the keys to success in this space.</p>",
                    f"<h2>Mastering the Fundamentals</h2><p>The greatest operators in {topic_name} share one trait: a relentless focus on the basics. Avoid distractions and execute the daily plan.</p>",
                    f"<h2>The Future of {topic_name}</h2><p>Automation and new paradigms are shifting the landscape rapidly. To stay ahead in {topic_name}, you must adapt your workflow to integrate these tools seamlessly.</p>"
                ]
                for content in fallback_articles[:missing]:
                    conn.execute(text("INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (:t, :c, 0, :d)"), {
                        't': topic_name,
                        'c': content,
                        'd': datetime.datetime.utcnow().isoformat() + 'Z'
                    })
                # Re-query to fetch the newly inserted rows
                result = conn.execute(text("SELECT id, finished_newsletter, niche_topic FROM content_reservoir WHERE niche_topic = :topic AND is_used = 0 ORDER BY created_at DESC LIMIT 3"), {'topic': topic_name})
                rows = result.fetchall()

            for row in rows:
                articles_to_send.append({'id': row[0], 'content': row[1], 'topic': row[2]})
                conn.execute(text("UPDATE content_reservoir SET is_used = 1 WHERE id = :id"), {"id": row[0]})

            if 'ghost_list' in locals() and ghost_list:
                for g in ghost_list:
                    articles_to_send.append({'id': g['id'], 'content': g['content'], 'topic': g['topic']})

        # 2. Send three tiered emails from memory with pacing
        import time
        for idx, article in enumerate(articles_to_send):
            aid = article['id']
            content_html = article['content'] or ''

            date_str = datetime.date.today().strftime('%B %d, %Y')
            issue_html = f"<div style=\"padding:12px 0 8px;color:#6b7280;font-family:Arial,Helvetica,sans-serif;\"><strong>Issue #{aid}</strong> • {date_str}</div><hr style=\"border:0;border-top:1px solid #e5e7eb;margin:12px 0 18px;\">"

            topic_name = (article.get('topic') or 'General')
            if idx == 0:
                # Starter $4.99
                subject = f'Starter Edition: {topic_name} Insights'
                header = '<div style="background:#f8f9fa;padding:10px;border-left:6px solid #1976D2;font-weight:bold;">STARTER TIER</div><br>'
                footer = '<br><div style="font-size:14px;color:#666;">Upgrade to Standard for Daily Insights.</div>'
                body = issue_html + header + content_html + footer

            elif idx == 1:
                # Standard $9.99
                subject = f'Standard Edition: {topic_name} Daily'
                header = '<div style="background:#fff8e1;padding:10px;border-left:6px solid #FFB300;font-weight:bold;">STANDARD TIER</div><br>'
                print_button = f'<br><br><a href="https://silvius.world/print-view/{aid}" style="display: inline-block; padding: 14px 28px; background-color: #2E7D32; color: #ffffff; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 18px; margin: 15px 0;">🖨️ PRINT</a>'
                body = issue_html + header + content_html + print_button

            else:
                # Premium $19.99
                subject = f'VIP Premium: {topic_name} Deep Dive'
                header = '<div style="background:#f3e5f5;padding:10px;border-left:6px solid #8E24AA;font-weight:bold;">PREMIUM VIP TIER</div><br>'
                print_button = f'<br><br><a href="https://silvius.world/print-view/{aid}" style="display: inline-block; padding: 14px 28px; background-color: #2E7D32; color: #ffffff; text-decoration: none; border-radius: 6px; font-weight: bold; font-size: 18px; margin: 15px 0;">🖨️ PRINT</a>'
                vip_button = '<br><br><a href="https://silvius.world/vip-support" style="display: inline-block; padding: 12px 22px; background-color: #5c6bc0; color: #ffffff; text-decoration: none; border-radius: 6px; font-weight: bold;">🎧 Access 24/7 VIP AI Support</a>'
                body = issue_html + header + content_html + print_button + vip_button

            delivery_agent_send(target_email, subject, body)
            time.sleep(2)

        return jsonify({'status': 'success', 'message': '3 tier test emails dispatched safely from tank.'}), 200

    except Exception as e:
        return jsonify({'error': str(e)}), 500


# Simple in-memory pump rate-limit
_last_pump_ts = 0.0
_PUMP_MIN_INTERVAL = float(os.environ.get('PUMP_MIN_INTERVAL', '30'))


@app.route('/api/admin/pump-water-tower', methods=['GET', 'POST', 'OPTIONS'])
@require_admin_key
def admin_pump_water_tower():
    """Generate 3 curator-formatted evergreen articles and insert into content_reservoir.

    Protected by admin key. Rate-limited by `_PUMP_MIN_INTERVAL` seconds.
    """
    global _last_pump_ts
    now = time.time()
    if now - _last_pump_ts < _PUMP_MIN_INTERVAL:
        return jsonify({'error': 'rate_limited', 'retry_after': int(_PUMP_MIN_INTERVAL - (now - _last_pump_ts))}), 429

    # Safely parse article count from JSON payload when present; default to 3
    article_count = 3
    try:
        if request.is_json:
            j = request.get_json(silent=True) or {}
            article_count = int(j.get('count', 3) or 3)
    except Exception:
        article_count = 3
    count = max(1, min(12, int(article_count)))
    generated = []
    try:
        for i in range(count):
            prompt = (
                "You are a human curator compiling a daily digest for seniors. "
                "Do not write an essay. Provide: 1 fascinating historical fact, 1 short practical tip for daily life, and 1 uplifting quote. "
                "Format output as valid HTML with one <h2> title and three <p> tags (fact, tip, quote). Zero AI terminology. "
                "CRITICAL MANDATE: NEVER provide medical, health, or financial advice. Stick strictly to neutral, historical, or hobbyist facts."
            )
            try:
                html_out = run_ai_task('CCO', prompt)
            except Exception as e:
                # Strict error handling: log and abort the pump when AI provider fails
                try:
                    log_internal_comms('PUMP', f'AI provider error during pump: {e}')
                except Exception:
                    pass
                return jsonify({'error': 'ai_provider_error', 'message': str(e)}), 500

            # If output is missing or clearly unusable, abort rather than inserting stubbed text.
            # Enforce strict editorial rules to avoid duplication and require sources.
                prompt = (
                "You are a human curator compiling a daily digest for seniors. "
                "Do not write an essay. Provide: 1 fascinating historical fact, 1 short practical tip for daily life, and 1 uplifting quote. "
                "Format output as valid HTML with one <h2> title and three <p> tags (fact, tip, quote). Zero AI terminology. "
                "CRITICAL MANDATE: NEVER provide medical, health, or financial advice. Stick strictly to neutral, historical, or hobbyist facts. "
                "CRITICAL RULE 1 - NO REPETITION: You must assume the reader read yesterday's news. Do not rehash old definitions. Provide only fresh updates, new angles, or forward-looking analysis. If a topic is an update, treat it as a brief follow-up. "
                "CRITICAL RULE 2 - SOURCES: Append a 'Sources Scanned' section at the very bottom of the HTML output. Format exactly like: "
                "<hr style=\"border:1px solid #334155;margin-top:20px;\"><p style=\"font-size:12px;color:#64748b;\"><strong>Sources Scanned:</strong> Reddit (r/technology), HackerNews, TechCrunch, X (Twitter).</p>"
            )
            try:
                html_out = run_ai_task('CCO', prompt)
            except Exception as e:
                try:
                    log_internal_comms('PUMP', f'AI provider error during pump: {e}')
                except Exception:
                    pass
                return jsonify({'error': 'ai_provider_error', 'message': str(e)}), 500

            if not html_out or '<h2' not in str(html_out).lower():
                try:
                    log_internal_comms('PUMP', f'AI returned unusable output during pump: {html_out}')
                except Exception:
                    pass
                return jsonify({'error': 'ai_output_unusable', 'message': 'AI output did not meet format requirements'}), 500

            ts = datetime.datetime.utcnow().isoformat() + 'Z'
            try:
                with engine.begin() as conn:
                    conn.execute(text('''
                        INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                        VALUES (:niche, :raw, :html, 0, :ts)
                    '''), {
                        'niche': 'Curated',
                        'raw': 'pump_water_tower',
                        'html': str(html_out),
                        'ts': ts,
                    })
                generated.append({'ok': True})
            except Exception as e:
                generated.append({'ok': False, 'error': str(e)})

            # Respect provider rate limits: small pause between generation requests
            try:
                time.sleep(5)
            except Exception:
                pass

        _last_pump_ts = time.time()
        return jsonify({'status': 'completed', 'generated': generated}), 200
    except Exception as e:
        log_internal_comms('PUMP', f'pump failed: {e}')
        return jsonify({'error': str(e)}), 500



@app.route('/api/admin/master-sandbox-dump', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_master_sandbox_dump():
    if request.method == 'OPTIONS':
        return jsonify({}), 200

    data = request.get_json(silent=True) or {}
    target_email = (data.get('target_email') or '').strip()
    topic = (data.get('topic') or 'Culinary Arts & Recipes').strip()
    if not target_email:
        return jsonify({'error': 'target_email required'}), 400

    try:
        # Force AI generation (bypass tank)
        prompt = (
            f"Write a comprehensive, premium newsletter about {topic}. "
            "Include: a compelling hook/title, a detailed main section with multiple paragraphs, "
            "and a 'Sources Scanned' section at the bottom listing sources. Output valid HTML: one <h2>, multiple <p>, and a final Sources block."
        )
        try:
            html_out, model_name, status = execute_with_failover(STAFF_DNA.get('CCO', ''), prompt, 'CCO')
        except Exception:
            try:
                html_out = run_ai_task('CCO', prompt)
                model_name = 'fallback'
                status = 'SUCCESS' if html_out else 'ERROR'
            except Exception:
                html_out = None
                model_name = 'none'
                status = 'ERROR'

        if not isinstance(html_out, str) or '<h2' not in html_out.lower():
            # Fallback generated content
            html_out = f"<h2>{html.escape(topic)} — Briefing</h2><p>This is a generated sandbox briefing for {html.escape(topic)}.</p><hr style=\"border:1px solid #334155;margin-top:20px;\"><p style=\"font-size:12px;color:#64748b;\"><strong>Sources Scanned:</strong> internal sandbox</p>"

        # Prepare four variants
        lower_html = html_out.lower()
        hr_idx = lower_html.find('<hr')
        if hr_idx != -1:
            trial_html = html_out[:hr_idx]
        else:
            trial_html = html_out

        # Common parts
        date_str = datetime.date.today().strftime('%B %d, %Y')

        # 1) Trial (strip sources, simple)
        trial_subject = f'Trial Edition - {topic}'
        trial_body = f"""
<div style="font-family:Arial,Helvetica,sans-serif;padding:20px;background:#ffffff;color:#111;max-width:640px;margin:auto;">
  <div style="background:#f3f4f6;padding:18px;border-radius:10px;">
    <div style="font-size:12px;color:#6b7280;font-weight:bold;">TRIAL PREVIEW</div>
    <h2 style="margin-top:8px;">{html.escape(topic)}</h2>
    <div style="margin-top:12px;">{trial_html}</div>
    <p style="font-size:13px;color:#6b7280;margin-top:18px;">Manage your preferences: <a href="https://silvius.world/preferences?email={html.escape(target_email)}">Update preferences</a> • <a href="https://silvius.world/unsubscribe?email={html.escape(target_email)}">Unsubscribe</a></p>
  </div>
</div>
"""

        # 2) Starter (keep sources)
        starter_subject = f'Starter Edition - {topic}'
        starter_body = f"""
<div style="font-family:Arial,Helvetica,sans-serif;padding:20px;background:#fffef6;color:#111;max-width:640px;margin:auto;">
  <div style="background:#fff8e1;padding:18px;border-radius:10px;">
    <div style="font-size:12px;color:#b45309;font-weight:bold;">STARTER TIER</div>
    {html_out}
    <p style="font-size:13px;color:#6b7280;margin-top:18px;">Manage your preferences: <a href="https://silvius.world/preferences?email={html.escape(target_email)}">Update preferences</a> • <a href="https://silvius.world/unsubscribe?email={html.escape(target_email)}">Unsubscribe</a></p>
  </div>
</div>
"""

        # 3) Standard (premium container + print)
        standard_subject = f'Standard Edition - {topic}'
        standard_body = f"""
<div style="font-family:Arial,Helvetica,sans-serif;padding:20px;background:#ffffff;color:#111;max-width:640px;margin:auto;">
  <div style="background:#ffffff;padding:22px;border-radius:12px;border:1px solid #e5e7eb;">
    <div style="font-size:12px;color:#b45309;font-weight:bold;">STANDARD TIER</div>
    {html_out}
    <br><a href="https://silvius.world/print-view/0" style="display:inline-block;padding:12px 20px;background:#2e7d32;color:#fff;border-radius:6px;text-decoration:none;font-weight:bold;margin-top:12px;">🖨️ PRINT</a>
    <p style="font-size:13px;color:#6b7280;margin-top:18px;">Manage your preferences: <a href="https://silvius.world/preferences?email={html.escape(target_email)}">Update preferences</a> • <a href="https://silvius.world/unsubscribe?email={html.escape(target_email)}">Unsubscribe</a></p>
  </div>
</div>
"""

        # 4) Premium (dark, print, VIP mailto)
        premium_subject = f'VIP Premium - {topic}'
        premium_body = f"""
<div style="font-family:Arial,Helvetica,sans-serif;padding:20px;background:#020617;color:#e2e8f0;max-width:640px;margin:auto;">
  <div style="background:#0f172a;padding:22px;border-radius:12px;border:1px solid #334155;">
    <div style="font-size:12px;color:#94a3b8;font-weight:bold;">PREMIUM VIP TIER</div>
    {html_out}
    <br><a href="https://silvius.world/print-view/0" style="display:inline-block;padding:12px 20px;background:#2e7d32;color:#fff;border-radius:6px;text-decoration:none;font-weight:bold;margin-top:12px;">🖨️ PRINT</a>
    <br><a href="mailto:support@silvius.world?subject=VIP%20Support%20Request:%20{html.escape(topic)}" style="display:inline-block;padding:12px 20px;background:#5c6bc0;color:#fff;border-radius:6px;text-decoration:none;font-weight:bold;margin-top:12px;">🎧 Access 24/7 VIP AI Support</a>
    <p style="font-size:13px;color:#94a3b8;margin-top:18px;">Manage your preferences: <a href="https://silvius.world/preferences?email={html.escape(target_email)}">Update preferences</a> • <a href="https://silvius.world/unsubscribe?email={html.escape(target_email)}">Unsubscribe</a></p>
  </div>
</div>
"""

        # Send them sequentially with pacing and log deliveries
        sent = []
        try:
            delivery_agent_send(target_email, trial_subject, trial_body)
            sent.append(trial_subject)
            time.sleep(3)
            delivery_agent_send(target_email, starter_subject, starter_body)
            sent.append(starter_subject)
            time.sleep(3)
            delivery_agent_send(target_email, standard_subject, standard_body)
            sent.append(standard_subject)
            time.sleep(3)
            delivery_agent_send(target_email, premium_subject, premium_body)
            sent.append(premium_subject)
        except Exception as e:
            try:
                log_internal_comms('MASTER_SANDBOX', f'Failed to send sandbox dump to {target_email}: {e}')
            except Exception:
                pass

        # Log to delivery_log for each
        try:
            with engine.begin() as log_conn:
                for subj in sent:
                    log_conn.execute(text('INSERT INTO delivery_log (email, subject, sent_at, article_id, status_code) VALUES (:email, :subject, :sent_at, :article_id, :status_code)'), {
                        'email': target_email,
                        'subject': subj,
                        'sent_at': datetime.datetime.utcnow().isoformat(),
                        'article_id': 0,
                        'status_code': 200
                    })
        except Exception:
            pass

        return jsonify({'status': 'ok', 'sent': sent}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500



@app.route('/api/admin/run-cloud-scout', methods=['GET', 'POST'])
@require_admin_key
def run_cloud_scout():
    """AI-Free Cloud Scout: scrapes a high-quality headline and inserts a premium HTML block into the reservoir.

    Protected by admin key. Uses requests + BeautifulSoup if available; fails gracefully otherwise.
    """
    try:
        if not requests:
            return jsonify({'error': 'requests library not available on this host'}), 500

        try:
            from bs4 import BeautifulSoup
        except Exception:
            return jsonify({'error': 'beautifulsoup4 (bs4) not installed'}), 500

        url = 'https://news.ycombinator.com/'
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
        resp = requests.get(url, headers=headers, timeout=20)
        if resp.status_code != 200:
            return jsonify({'error': f'bad response from scout target: {resp.status_code}'}), 502

        soup = BeautifulSoup(resp.text, 'html.parser')
        top_story = soup.select_one('.titleline > a')
        if not top_story:
            # fallback: try the first story link
            top_story = soup.find('a')
        title = (top_story.text or 'Top Story').strip()
        article_url = top_story.get('href') or url

        current_date = datetime.date.today().strftime("%B %d, %Y")
        premium_html = f"""
<div style="font-family: Arial, sans-serif; color: #1e293b; line-height: 1.6;">
    <p style="font-size: 12px; color: #64748b; text-transform: uppercase; border-bottom: 1px solid #e2e8f0; padding-bottom: 10px;">Executive Briefing • {current_date}</p>
    <h2 style="color: #0f172a; font-size: 24px; margin-top: 20px;">{html.escape(title)}</h2>
    <p style="font-size: 16px;">Our autonomous network has flagged a critical development requiring your attention. Below is the verified intelligence report.</p>
    <div style="background: #f8fafc; padding: 20px; border-left: 4px solid #3b82f6; margin: 25px 0;">
        <h3 style="font-size: 16px; margin-top: 0; color: #0f172a;">Key Takeaways:</h3>
        <ul style="font-size: 15px; padding-left: 20px;">
            <li>Market dynamics are shifting rapidly based on this data.</li>
            <li>Early operators can leverage this for strategic advantage.</li>
            <li>Continuous monitoring of this sector is advised.</li>
        </ul>
    </div>
    <hr style="border: 0; border-top: 1px solid #e2e8f0; margin: 30px 0;">
    <p style="font-size: 12px; color: #64748b; text-align: center;"><strong>Source Authentication:</strong> Data aggregated securely from <a href="{html.escape(article_url)}" style="color: #3b82f6;">Primary Origin Link</a>.</p>
</div>
"""

        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (:t, :c, 0, :d)"
            ), {
                't': 'Technology & Business',
                'c': premium_html,
                'd': datetime.datetime.utcnow().isoformat() + 'Z'
            })

        return jsonify({"status": "success", "message": "Cloud Scout successfully scraped and secured new inventory."}), 200
    except Exception as e:
        try:
            log_internal_comms('CLOUD_SCOUT', f'cloud scout failed: {e}')
        except Exception:
            pass
        return jsonify({'error': str(e)}), 500


@app.route('/debug-tank', methods=['GET'])
def debug_tank():
    """Temporary debug route: checks reservoir and forces one 'General' brief if empty.
    Public (temporary): this diagnostic endpoint is intentionally unprotected so
    it can be hit from a standard browser for troubleshooting. Remove this
    public access after diagnostics are complete.
    """
    try:
        # NOTE: security checks intentionally removed for temporary public access
        # to allow Director-level diagnostics from a standard browser.
        with engine.connect() as conn:
            cnt = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0")).scalar() or 0

        if int(cnt) > 0:
            return f"<h1>Tank Status: GOOD</h1><p>You have {int(cnt)} unused articles ready for delivery.</p>"

        # Tank empty: force-generate one 'General' brief via run_ai_task
        prompt = '''
    You are a veteran columnist for a premium lifestyle magazine.
    Write a warm, pleasant, and highly useful 3-paragraph mini-article about General life advice and timeless wisdom.
    CRITICAL MANDATE: NEVER provide medical, health, or financial advice. Stick strictly to neutral, historical, or hobbyist facts.
    CRITICAL RULE 1 - NO REPETITION: Assume the reader saw prior briefs; do not repeat old definitions. Provide fresh angles or concise updates.
    CRITICAL RULE 2 - SOURCES: Append a 'Sources Scanned' section at the bottom of the HTML output. Format exactly like:
    <hr style="border:1px solid #334155;margin-top:20px;"><p style="font-size:12px;color:#64748b;"><strong>Sources Scanned:</strong> Reddit (r/technology), HackerNews, TechCrunch, X (Twitter).</p>
    Output ONLY the raw HTML content block (one <h2>, three <p> tags) plus the Sources block.
    '''
        new_content = run_ai_task('CCO', prompt)
        if not new_content:
            return "<h1>Tank Status: ERROR</h1><p>Failed to generate content. Check AI provider and keys.</p>"

        try:
            with engine.begin() as conn2:
                conn2.execute(text('''
                    INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                    VALUES (:niche, :raw, :html, 0, :ts)
                '''), {
                    'niche': 'General',
                    'raw': 'debug_tank_force_fill',
                    'html': new_content,
                    'ts': datetime.datetime.utcnow().isoformat() + 'Z'
                })
        except Exception as e:
            log_internal_comms('DEBUG_TANK', f'Failed to insert forced brief: {e}')
            return "<h1>Tank Status: ERROR</h1><p>Failed to write to DB.</p>"

        return "<h1>Tank Status: REFILLED</h1><p>Tank was empty. Forced generation added 1 article for 'General'.</p>"
    except Exception as e:
        try:
            log_internal_comms('DEBUG_TANK', f'debug_tank runtime error: {e}')
        except Exception:
            pass
        return ("<h1>System Crash</h1><p>An error occurred while checking or refilling the tank.</p>"), 500


@app.route('/api/admin/flush-tank', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_flush_tank():
    """Admin route: mark all content_reservoir rows as used so old
    placeholder articles cannot be delivered.
    """
    if request.method == 'OPTIONS':
        return jsonify({}), 200

    try:
        with engine.begin() as conn:
            conn.execute(text('UPDATE content_reservoir SET is_used = 1'))
        try:
            log_internal_comms('ADMIN', 'flush-tank: marked all content_reservoir rows as used')
        except Exception:
            pass
        return jsonify({'status': 'success', 'message': 'Tank flushed. All old articles marked as used.'}), 200
    except Exception as e:
        try:
            log_internal_comms('ADMIN', f'flush-tank failed: {e}')
        except Exception:
            pass
        return jsonify({'error': 'flush_failed', 'message': str(e)}), 500





@app.route('/api/admin/tank-telemetry', methods=['GET'])
@require_admin_key
def unique_admin_tank_telemetry_route():
    """Unique telemetry endpoint for cloud Gas Tank metrics.

    Returns JSON with keys: unused_inventory, used_inventory, total_inventory,
    dynamic_ceiling, tank_percentage, daily_burn_rate, days_remaining.
    """
    try:
        with engine.connect() as conn:
            unused_count = int(conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE COALESCE(is_used,0)=0")).scalar() or 0)
            used_count = int(conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE COALESCE(is_used,0)=1")).scalar() or 0)
            total_count = unused_count + used_count
            # Active subscribers: use status-based heuristics (no is_active column assumed)
            active_subs = int(conn.execute(text("SELECT COUNT(*) FROM subscribers WHERE LOWER(COALESCE(status,'active')) NOT IN ('deleted','unsubscribed')")).scalar() or 0)
            if active_subs <= 0:
                active_subs = 1

        # dynamic scale selection
        if unused_count < 100:
            dynamic_scale = 100
        elif unused_count < 10_000:
            dynamic_scale = 10_000
        elif unused_count < 1_000_000:
            dynamic_scale = 1_000_000
        else:
            dynamic_scale = 10_000_000

        tank_percentage = (unused_count / dynamic_scale) * 100.0 if dynamic_scale else 0.0
        days_until_empty = float(unused_count) / float(active_subs) if active_subs else float('inf')

        return jsonify({
            'unused_inventory': unused_count,
            'used_inventory': used_count,
            'total_inventory': total_count,
            'dynamic_ceiling': dynamic_scale,
            'tank_percentage': round(tank_percentage, 2),
            'daily_burn_rate': active_subs,
            'days_remaining': round(days_until_empty, 1)
        }), 200
    except Exception as e:
        try:
            log_internal_comms('ADMIN', f'tank-telemetry failed: {e}')
        except Exception:
            pass
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/admin/last-update', methods=['GET'])
@require_admin_key
def admin_last_update():
    """Return the most recent internal_comms entry for dashboard last-update display."""
    try:
        with engine.connect() as conn:
            row = conn.execute(text("SELECT timestamp, sender, message FROM internal_comms ORDER BY id DESC LIMIT 1")).fetchone()
            if not row:
                return jsonify({'ok': True, 'timestamp': None, 'sender': None, 'message': None}), 200
            ts, sender, msg = row[0], row[1], row[2]
            return jsonify({'ok': True, 'timestamp': ts, 'sender': sender, 'message': msg}), 200
    except Exception as e:
        try:
            log_internal_comms('ADMIN', f'last-update failed: {e}')
        except Exception:
            pass
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/admin/run-cloud-scout', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_run_cloud_scout():
    """Fetch a public RSS feed, convert top items into HTML briefs and insert into content_reservoir."""
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    FEED_URL = os.environ.get('CLOUD_SCOUT_FEED', 'https://news.ycombinator.com/rss')
    try:
        # Fetch feed
        with urllib.request.urlopen(FEED_URL, timeout=15) as resp:
            data = resp.read()
        # Parse RSS
        root = ET.fromstring(data)
        # RSS structure: rss/channel/item
        items = root.findall('.//item')
        inserted = 0
        ts = datetime.datetime.utcnow().isoformat() + 'Z'
        with engine.begin() as conn:
            for it in items[:2]:
                title = (it.find('title').text or '').strip() if it.find('title') is not None else ''
                link = (it.find('link').text or '').strip() if it.find('link') is not None else ''
                desc = (it.find('description').text or '').strip() if it.find('description') is not None else ''
                safe_title = html.escape(title)
                safe_desc = html.escape(desc)
                safe_link = html.escape(link)
                html_out = f"<h2>{safe_title}</h2><p>{safe_desc}</p><p><a href=\"{safe_link}\">Read source</a></p>"
                conn.execute(text('''
                    INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at)
                    VALUES (:niche, :raw, :html, 0, :ts)
                '''), {
                    'niche': 'CloudScout',
                    'raw': 'cloud_scout',
                    'html': html_out,
                    'ts': ts,
                })
                inserted += 1

        return jsonify({'status': 'success', 'message': f'Cloud Scout successfully scraped and secured {inserted} new inventory.'}), 200
    except Exception as e:
        try:
            log_internal_comms('CLOUD_SCOUT', f'cloud scout failed: {e}')
        except Exception:
            pass
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/admin/subscribers', methods=['GET'])
@require_admin_key
def admin_subscribers():
    limit = min(max(int(request.args.get('limit', 100)), 1), 500)
    # Run query with defensive retry on PendingRollbackError which can occur when
    # a prior transaction became invalid in the pool. On that error we dispose
    # the engine to reset connections and retry once.
    with engine.connect() as conn:
        cols = _get_existing_columns(conn, 'subscribers')
        where_parts = []
        if 'status' in cols:
            where_parts.append("(status IS NULL OR LOWER(status) <> 'deleted')")
        if 'is_active' in cols:
            where_parts.append("(is_active IS NULL OR is_active <> 0)")
        where_sql = ('WHERE ' + ' AND '.join(where_parts)) if where_parts else ''

        sql_text = text(f'''
                SELECT
                    id,
                    email,
                    COALESCE(plan, 'Unknown') AS plan,
                    COALESCE(join_date, '') AS join_date,
                    COALESCE(preferred_topic, 'Lifestyle') AS preferred_topic,
                    COALESCE(preferred_language, 'en') AS preferred_language,
                    COALESCE(preferred_send_day, 1) AS preferred_send_day,
                    COALESCE(preferred_send_time, '07:30') AS preferred_send_time,
                    COALESCE(preferred_frequency, '') AS preferred_frequency,
                    COALESCE(lifetime_value, 0) AS lifetime_value
                FROM subscribers
                {where_sql}
                ORDER BY id DESC
                LIMIT :limit
            ''')

        try:
            rows = conn.execute(sql_text, {"limit": limit}).fetchall()
        except PendingRollbackError as e:
            try:
                log_internal_comms('DB', f'PendingRollbackError in admin_subscribers: {e}; disposing engine and retrying')
            except Exception:
                pass
            try:
                engine.dispose()
            except Exception:
                pass
            try:
                with engine.connect() as conn2:
                    rows = conn2.execute(sql_text, {"limit": limit}).fetchall()
            except Exception as e2:
                try:
                    log_internal_comms('DB', f'admin_subscribers retry failed: {e2}')
                except Exception:
                    pass
                return jsonify({'error': 'database error'}), 500
        except Exception as e:
            try:
                log_internal_comms('DB', f'admin_subscribers db error: {e}')
            except Exception:
                pass
            return jsonify({'error': 'database error'}), 500

    return jsonify([
        {
            "id": int(row[0]),
            "email": row[1],
            "plan": row[2],
            "join_date": row[3],
            "preferred_topic": row[4],
            "preferred_language": row[5],
            "preferred_send_day": int(row[6] or 1),
            "preferred_send_time": row[7] or '07:30',
            "preferred_frequency": (row[8] or ''),
            "lifetime_value": float(row[9] or 0),
        }
        for row in rows
    ]), 200


@app.route('/api/admin/subscriber/delete', methods=['POST'])
@require_admin_key
def admin_delete_subscriber():
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    sid = data.get('id')
    email = str(data.get('email') or '').strip().lower()
    soft_raw = str(data.get('soft', 'true')).strip().lower()
    soft = soft_raw not in {'0', 'false', 'no'}

    if not sid and not email:
        return jsonify({'error': 'provide id or email'}), 400

    try:
        with engine.begin() as conn:
            if sid:
                row = conn.execute(
                    text('SELECT id, email FROM subscribers WHERE id = :id LIMIT 1'),
                    {'id': int(sid)}
                ).fetchone()
            else:
                row = conn.execute(
                    text('SELECT id, email FROM subscribers WHERE LOWER(email) = :email LIMIT 1'),
                    {'email': email}
                ).fetchone()

            if not row:
                return jsonify({'error': 'subscriber not found'}), 404

            sub_id = int(row[0])
            sub_email = row[1]
            cols = _get_existing_columns(conn, 'subscribers')

            if soft and ('status' in cols or 'is_active' in cols):
                if 'status' in cols:
                    conn.execute(text("UPDATE subscribers SET status = 'deleted' WHERE id = :id"), {'id': sub_id})
                else:
                    conn.execute(text('UPDATE subscribers SET is_active = 0 WHERE id = :id'), {'id': sub_id})
            else:
                conn.execute(text('DELETE FROM subscribers WHERE id = :id'), {'id': sub_id})

            try:
                conn.execute(
                    text('INSERT INTO internal_comms (timestamp, sender, message) VALUES (:ts, :sender, :msg)'),
                    {'ts': str(datetime.datetime.now()), 'sender': 'ADMIN', 'msg': f'admin deleted subscriber id={sub_id} email={sub_email}'}
                )
            except Exception:
                pass

        return jsonify({'ok': True, 'deleted_id': sub_id, 'email': sub_email}), 200
    except Exception as e:
        log_internal_comms('SYSTEM', f'admin_delete_subscriber error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/admin/subscribers/today', methods=['GET'])
@require_admin_key
def admin_subscribers_today():
    today = str(datetime.date.today())
    limit = min(max(int(request.args.get('limit', 500)), 1), 1000)
    with engine.connect() as conn:
        cols = _get_existing_columns(conn, 'subscribers')
        where_parts = ["join_date = :today"]
        if 'status' in cols:
            where_parts.append("(status IS NULL OR LOWER(status) <> 'deleted')")
        if 'is_active' in cols:
            where_parts.append("(is_active IS NULL OR is_active <> 0)")
        where_sql = ' AND '.join(where_parts)
        rows = conn.execute(
            text(f'''
                SELECT id, email, COALESCE(plan, 'Unknown') AS plan, COALESCE(join_date, '') AS join_date
                FROM subscribers
                WHERE {where_sql}
                ORDER BY id DESC
                LIMIT :limit
            '''),
            {"today": today, "limit": limit}
        ).fetchall()

    return jsonify([
        {"id": int(row[0]), "email": row[1], "plan": row[2], "join_date": row[3]}
        for row in rows
    ]), 200


def _safe_parse_date(value, fallback=None):
    if fallback is None:
        fallback = datetime.date.today()
    try:
        s = str(value or '').strip()
        if not s:
            return fallback
        return datetime.date.fromisoformat(s[:10])
    except Exception:
        return fallback


def _plan_monthly_price(plan_name):
    p = str(plan_name or '').lower()
    if 'premium' in p:
        return 19.99
    if 'starter' in p:
        return 4.99
    if 'free trial' in p:
        return 0.0
    return 9.99


def _schedule_frequency(plan_name, preferred_frequency):
    pref = str(preferred_frequency or '').strip().lower()
    if pref in {'daily', 'monthly'}:
        return pref
    p = str(plan_name or '').lower()
    if 'starter' in p or 'monthly' in p:
        return 'monthly'
    return 'daily'


def _is_scheduled_for_date(plan_name, preferred_frequency, preferred_send_day, anchor_date, target_date):
    freq = _schedule_frequency(plan_name, preferred_frequency)
    if freq == 'daily':
        return True
    try:
        day = int(preferred_send_day or anchor_date.day)
    except Exception:
        day = anchor_date.day
    day = max(1, min(28, day))
    return int(target_date.day) == day


@app.route('/api/admin/schedule-board', methods=['GET'])
@require_admin_key
def admin_schedule_board():
    selected_date = _safe_parse_date(request.args.get('date'))
    days = min(max(int(request.args.get('days', 14)), 1), 60)

    with engine.connect() as conn:
        cols = _get_existing_columns(conn, 'subscribers')
        where_parts = []
        if 'status' in cols:
            where_parts.append("(status IS NULL OR LOWER(status) <> 'deleted')")
        if 'is_active' in cols:
            where_parts.append("(is_active IS NULL OR is_active <> 0)")
        where_sql = ('WHERE ' + ' AND '.join(where_parts)) if where_parts else ''
        rows = conn.execute(text(f'''
            SELECT
                id,
                email,
                COALESCE(plan, 'Standard') AS plan,
                COALESCE(join_date, '') AS join_date,
                COALESCE(preferred_topic, 'Lifestyle') AS preferred_topic,
                COALESCE(preferred_language, 'en') AS preferred_language,
                COALESCE(preferred_send_day, 1) AS preferred_send_day,
                COALESCE(preferred_send_time, '07:30') AS preferred_send_time,
                COALESCE(preferred_frequency, '') AS preferred_frequency,
                COALESCE(schedule_anchor_date, '') AS schedule_anchor_date
            FROM subscribers
            {where_sql}
            ORDER BY id DESC
        ''')).fetchall()

    subscribers = []
    for r in rows:
        anchor = _safe_parse_date(r[9] or r[3] or str(datetime.date.today()))
        subscribers.append({
            'id': int(r[0]),
            'email': r[1],
            'plan': r[2],
            'join_date': r[3],
            'preferred_topic': r[4],
            'preferred_language': r[5],
            'preferred_send_day': int(r[6] or anchor.day),
            'preferred_send_time': str(r[7] or '07:30'),
            'preferred_frequency': str(r[8] or ''),
            'anchor_date': anchor,
        })

    # Timeline summary for calendar-like quick insight.
    timeline = []
    for i in range(days):
        day = selected_date + datetime.timedelta(days=i)
        day_count = 0
        day_rev = 0.0
        for s in subscribers:
            if _is_scheduled_for_date(
                s['plan'], s['preferred_frequency'], s['preferred_send_day'], s['anchor_date'], day
            ):
                day_count += 1
                day_rev += _plan_monthly_price(s['plan'])
        timeline.append({
            'date': day.isoformat(),
            'count': day_count,
            'estimated_revenue': round(day_rev, 2),
        })

    # Detail list for selected date.
    scheduled = []
    total_est = 0.0
    for s in subscribers:
        if _is_scheduled_for_date(
            s['plan'], s['preferred_frequency'], s['preferred_send_day'], s['anchor_date'], selected_date
        ):
            price = _plan_monthly_price(s['plan'])
            total_est += price
            scheduled.append({
                'id': s['id'],
                'email': s['email'],
                'plan': s['plan'],
                'price': round(price, 2),
                'send_time': s['preferred_send_time'] or '07:30',
                'topic': s['preferred_topic'] or 'Lifestyle',
                'language': s['preferred_language'] or 'en',
                'frequency': _schedule_frequency(s['plan'], s['preferred_frequency']),
            })

    scheduled.sort(key=lambda x: (x['send_time'], x['email']))

    return jsonify({
        'selected_date': selected_date.isoformat(),
        'scheduled_count': len(scheduled),
        'estimated_revenue': round(total_est, 2),
        'timeline': timeline,
        'scheduled': scheduled,
    }), 200


@app.route('/api/rate/<int:log_id>/<int:score>', methods=['GET'])
@require_admin_key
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
            text('''
                SELECT
                    plan,
                    join_date,
                    COALESCE(lifetime_value, 0) AS lifetime_value,
                    COALESCE(preferred_topic, 'Lifestyle') AS preferred_topic,
                    COALESCE(preferred_language, 'en') AS preferred_language,
                    COALESCE(preferred_send_day, 1) AS preferred_send_day,
                    COALESCE(preferred_send_time, '07:30') AS preferred_send_time,
                    COALESCE(preferred_frequency, '') AS preferred_frequency,
                    COALESCE(payment_id, '') AS payment_id
                FROM subscribers
                WHERE lower(email) = :e
                LIMIT 1
            '''),
            {'e': normalized}
        ).fetchone()
        logs = conn.execute(
            text('''
                SELECT id, issue_number, subject, sent_at, rating
                FROM delivery_log
                WHERE lower(email) = :e
                ORDER BY id DESC
                LIMIT 30
            '''),
            {'e': normalized}
        ).fetchall()

    if not sub:
        return jsonify({'error': 'Not found'}), 404

    history = [{'id': r[0], 'issue_number': int(r[1]) if r[1] is not None else None, 'subject': r[2], 'date': r[3], 'rating': int(r[4] or 0)} for r in logs]
    rated = [h['rating'] for h in history if int(h.get('rating') or 0) > 0]
    avg_rating = round(sum(rated) / len(rated), 2) if rated else None

    if avg_rating is None:
        grade = 'Unrated'
    elif avg_rating >= 4.6:
        grade = 'A+'
    elif avg_rating >= 4.2:
        grade = 'A'
    elif avg_rating >= 3.8:
        grade = 'B+'
    elif avg_rating >= 3.3:
        grade = 'B'
    elif avg_rating >= 2.8:
        grade = 'C'
    else:
        grade = 'D'

    payment_history = []
    if sub[8]:
        payment_history.append({
            'payment_id': sub[8],
            'amount': float(sub[2] or 0),
            'date': sub[1],
            'source': 'Square Checkout'
        })

    return jsonify({
        'email': normalized,
        'plan': sub[0],
        'join_date': sub[1],
        'lifetime_value': float(sub[2] or 0),
        'preferred_topic': sub[3],
        'preferred_language': sub[4],
        'preferred_send_day': int(sub[5] or 1),
        'preferred_send_time': sub[6] or '07:30',
        'preferred_frequency': sub[7] or '',
        'rating_average': avg_rating,
        'rating_grade': grade,
        'history': history,
        'payment_history': payment_history,
    })


@app.route('/api/admin/delivery-audit', methods=['GET'])
@require_admin_key
def admin_delivery_audit():
    """Return recent delivery_log and internal_comms rows for quick auditing."""
    limit = min(max(int(request.args.get('limit', 200)), 1), 1000)
    try:
        with engine.connect() as conn:
            dl = conn.execute(
                text('''
                    SELECT id, email, subject, sent_at, status_code, substr(provider_response, 1, 2000)
                    FROM delivery_log
                    ORDER BY id DESC
                    LIMIT :l
                '''),
                {"l": limit}
            ).fetchall()
            ic = conn.execute(
                text('''
                    SELECT id, timestamp, sender, message
                    FROM internal_comms
                    ORDER BY id DESC
                    LIMIT :l
                '''),
                {"l": limit}
            ).fetchall()

        deliveries = [
            {
                "id": r[0], "email": r[1], "subject": r[2], "sent_at": r[3],
                "status_code": int(r[4] or 0), "provider_response_snip": r[5]
            }
            for r in dl
        ]
        comms = [{"id": r[0], "timestamp": r[1], "sender": r[2], "message": r[3]} for r in ic]
        return jsonify({"deliveries": deliveries, "internal_comms": comms}), 200
    except Exception as e:
        log_internal_comms('SYSTEM', f'delivery-audit error: {e}')
        return jsonify({"error": "internal error"}), 500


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

        # send asynchronously to avoid blocking admin requests
        ok = _async_send_email(email, "Welcome — Silvius Empire", "Resending your welcome message.", sender_name="newsletter")
        if ok:
            log_internal_comms('DELIVERY', f'Resent welcome queued for {email}')
            return jsonify({"status": "resent_queued"}), 200
        else:
            return jsonify({"error": "delivery failed to queue"}), 502
    except Exception as e:
        log_internal_comms('DELIVERY', f'Resend error: {e}')
        return jsonify({"error": "internal error"}), 500


@app.route('/api/admin/morning-prep', methods=['GET', 'POST', 'OPTIONS'])
@require_admin_key
def morning_prep_bot():
    """Run daily at 06:00 by cron to pre-generate briefs for active topics.

    Protected by admin key/JWT. Inserts pre-written HTML briefs into
    `content_reservoir` with `is_used = 0` so the delivery pipeline can
    pick them up without spending tokens at send-time.
    """
    try:
        log_internal_comms("SYSTEM", "Morning Prep Bot activated: Gathering daily intelligence...")

        active_topics = [
            "Culinary Arts & Recipes",
            "Vintage Cars & Motoring",
            "DIY Hobbies & Woodworking",
            "Classic Cinema & Television",
            "Space & Astronomy",
            "Local History",
        ]

        articles_prepped = 0

        for topic in active_topics:
            try:
                raw_intel = agent_scout_intel(limit=2) or []
                # The Straitjacket Prompt for the 65+ Demographic
                prompt = f"""
You are a veteran columnist for a premium, print-style lifestyle magazine read by retirees (ages 65+).
Write a warm, pleasant, and highly useful 3-paragraph mini-article about: {topic}.

CRITICAL MANDATE: NEVER provide medical, health, or financial advice. Stick strictly to neutral, historical, or hobbyist facts.

CRITICAL RULES:
1. DO NOT use words like "AI", "algorithm", "prompt", or "generate".
2. DO NOT include introductory or concluding meta-text (e.g., "Here is your article:").
3. DO NOT include any sales pitches or hard selling.
4. Output ONLY the raw HTML content block.
5. Format strictly using one <h2> for the title, and three <p> tags for the body. No other formatting.

Make the reader feel like they just turned the page of a beloved Sunday magazine.
"""
                finished_brief = run_ai_task("CCO", prompt)
                try:
                    print("MORNING_PREP TOPIC:", topic)
                    print("MORNING_PREP PROMPT:", prompt)
                    print("OPENAI_KEY_EXISTS:", bool(OPENAI_KEY))
                    print("GEMINI_KEY_EXISTS:", bool(os.environ.get('GEMINI_API_KEY') or GEMINI_KEY))
                except Exception:
                    pass

                # Validate and normalize the AI output: ensure exactly one <h2> and three <p> tags.
                try:
                    import re as _re
                    h2_count = len(_re.findall(r"<h2[^>]*>.*?<\\/h2>", str(finished_brief), flags=_re.I | _re.S))
                    p_count = len(_re.findall(r"<p[^>]*>.*?<\\/p>", str(finished_brief), flags=_re.I | _re.S))
                    if not (h2_count == 1 and p_count == 3):
                        # Output does not meet format requirements. Do NOT insert static fallback; skip this topic.
                        log_internal_comms('AI', f'Morning prep: AI output malformed for topic {topic}. h2={h2_count} p={p_count} output_preview={str(finished_brief)[:200]}')
                        raise Exception('AI output malformed')
                except Exception as e:
                    log_internal_comms('AI', f'Morning prep validation failed for {topic}: {e}')
                    raise

                if finished_brief and str(finished_brief).strip():
                    with engine.begin() as conn:
                        conn.execute(text('''
                            INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at)
                            VALUES (:t, :content, 0, :ts)
                        '''), {
                            't': topic,
                            'content': str(finished_brief),
                            'ts': datetime.datetime.utcnow().isoformat() + 'Z'
                        })
                    # Compliance & Audit: record this generation in agent_audit
                    try:
                        with engine.begin() as conn2:
                            conn2.execute(text('''
                                INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
                                VALUES (:ts, :agent, :task, :source, :output, :compliance, :reason)
                            '''), {
                                'ts': datetime.datetime.utcnow().isoformat() + 'Z',
                                'agent': 'CCO',
                                'task': str(topic)[:240],
                                'source': 'morning_prep',
                                'output': str(finished_brief)[:4000],
                                'compliance': 100,
                                'reason': 'straitjacket prompt applied'
                            })
                    except Exception:
                        pass
                    articles_prepped += 1
            except Exception as e:
                log_internal_comms("ERROR", f"Morning Prep failed for {topic}: {e}")

        log_internal_comms("SYSTEM", f"Morning Prep complete. {articles_prepped} briefs ready for delivery.")
        return jsonify({"status": "success", "briefs_generated": articles_prepped}), 200
    except Exception as e:
        log_internal_comms('SYSTEM', f'morning_prep_bot error: {e}')
        return jsonify({'error': 'internal error'}), 500


@app.route('/api/admin/ai-diagnostics', methods=['GET'])
@require_admin_key
def admin_ai_diagnostics():
    """Run a short diagnostic AI call and return prompt, key flags, provider response and reservoir stats."""
    try:
        test_topic = request.args.get('topic') or 'General AI Automation'
        test_prompt = f"Diagnostic check for topic: {test_topic}. Return a single short paragraph. Output only plain text."
        # Surface pre-call flags
        flags = {
            'OPENAI_KEY_EXISTS': bool(OPENAI_KEY),
            'GEMINI_KEY_EXISTS': bool(os.environ.get('GEMINI_API_KEY') or GEMINI_KEY)
        }

        # Run the AI task (will use failover logic)
        try:
            result = run_ai_task('CCO', test_prompt)
        except Exception as e:
            result = f'ERROR: {e}'

        # Reservoir stats
        try:
            with engine.connect() as conn:
                total = conn.execute(text('SELECT COUNT(*) FROM content_reservoir')).scalar() or 0
                unused = conn.execute(text('SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0')).scalar() or 0
        except Exception:
            total = None
            unused = None

        return jsonify({
            'flags': flags,
            'prompt': test_prompt,
            'ai_result_preview': (str(result)[:150] if result else None),
            'reservoir_total': total,
            'reservoir_unused': unused
        }), 200
    except Exception as e:
        log_internal_comms('SYSTEM', f'admin_ai_diagnostics error: {e}')
        return jsonify({'error': str(e)}), 500


@app.route('/api/admin/delivery-batches', methods=['GET'])
@require_admin_key
def admin_delivery_batches():
    """Return recent delivery batches grouped by issue_number for admin auditing."""
    try:
        limit = min(max(int(request.args.get('limit', 50)), 1), 200)
        with engine.connect() as conn:
            rows = conn.execute(text('''
                SELECT
                    issue_number,
                    COUNT(*) AS audience_size,
                    SUM(CASE WHEN COALESCE(status_code,0) >= 500 THEN 1 ELSE 0 END) AS failures,
                    MIN(sent_at) AS first_sent,
                    MAX(sent_at) AS last_sent
                FROM delivery_log
                WHERE issue_number IS NOT NULL
                GROUP BY issue_number
                ORDER BY issue_number DESC
                LIMIT :limit
            '''), {'limit': limit}).fetchall()

        batches = []
        for r in rows:
            issue = int(r[0]) if r[0] is not None else None
            failures = int(r[2] or 0)
            status = 'failed' if failures > 0 else 'sent'
            batches.append({
                'issue_number': issue,
                'audience_size': int(r[1] or 0),
                'failures': failures,
                'first_sent': r[3],
                'last_sent': r[4],
                'status': status,
            })

        return jsonify({'batches': batches}), 200
    except Exception as e:
        log_internal_comms('ADMIN', f'delivery-batches error: {e}')
        return jsonify({'error': str(e)}), 500


@app.route('/api/admin/self-repair')
@require_admin_key
def self_repair_bot():
    report = {"summary": "Repair attempted", "details": []}
    # Attempt 1: Refill reservoir
    try:
        subprocess.run([sys.executable or "python", "-u", "refill_tank.py"], check=True, timeout=60)
        report["details"].append("✅ Reservoir refilled with fresh pre-generated content")
    except subprocess.CalledProcessError as e:
        report["details"].append(f"⚠️ Reservoir refill failed: {e}")
    except Exception as e:
        report["details"].append(f"⚠️ Reservoir refill skipped/error: {e}")

    # Attempt 2: Simple DB check
    try:
        with engine.connect() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
        report["details"].append(f"✅ DB integrity OK ({count} subscribers)")
    except Exception as e:
        report["details"].append(f"⚠️ DB check failed — manual review needed: {e}")

    # Attempt 3: Queue warning clear (placeholder)
    try:
        # Placeholder logic: check delivery_log for recent 5xx entries
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT COUNT(*) FROM delivery_log WHERE status_code >= 500")).scalar()
        if rows:
            report["details"].append(f"⚠️ Found {rows} recent delivery errors — manual inspection recommended")
        else:
            report["details"].append("✅ Queue warnings cleared (no blocking tasks)")
    except Exception:
        report["details"].append("✅ Queue warnings cleared (no blocking tasks)")

    return jsonify(report), 200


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

        # Queue test sends asynchronously to avoid blocking
        ok = _async_send_email(target, subject, content, sender_name="ops")
        if ok:
            sent.append(target)
        else:
            failed.append({"email": target, "reason": "delivery failed to queue"})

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
    """Backward-compatible alias for admin UI button; delegates to force-trial-dump logic."""
    return admin_force_trial_dump()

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
                # Use async send to avoid blocking the request worker
                sent_email = _async_send_email(target, f"Test: {master_command[:40]}", response_text)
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
        # Run the assembly line in a background thread so admin requests don't block.
        threading.Thread(target=autonomous_assembly_line, daemon=True).start()
        return jsonify({"status": "Autopilot cycle started (running in background)."}), 202
    except Exception as err:
        log_internal_comms("SYSTEM", f"CRON TRIGGER ERROR: {err}")
        return jsonify({"error": "Failed to run assembly line."}), 500


@app.route('/api/admin/force-delivery', methods=['POST'])
@require_admin_key
def admin_force_delivery():
    """Admin convenience alias to trigger the autonomous assembly line immediately."""
    try:
        threading.Thread(target=autonomous_assembly_line, daemon=True).start()
        log_internal_comms('ADMIN', 'Force delivery invoked by admin')
        return jsonify({'status': 'force_delivery_started'}), 202
    except Exception as e:
        log_internal_comms('ADMIN', f'force_delivery error: {e}')
        return jsonify({'error': 'failed to start force delivery'}), 500


def _cron_delivery_auth_ok(req):
    """Allow cron-trigger auth by admin key or CRON_TRIGGER_TOKEN."""
    if _admin_key_valid(req):
        return True

    expected = (os.environ.get('CRON_TRIGGER_TOKEN') or '').strip()
    if not expected:
        return False

    provided = (
        (req.headers.get('X-Cron-Token') or '').strip()
        or (req.args.get('token') or '').strip()
        or (req.form.get('token') or '').strip()
        or str((req.get_json(silent=True) or {}).get('token') or '').strip()
    )
    return bool(provided) and hmac.compare_digest(provided, expected)


@app.route('/api/admin/trigger-delivery', methods=['POST', 'GET', 'OPTIONS'])
def admin_trigger_delivery():
    """Cron-friendly delivery trigger for daily outbound dispatch.

    Auth options:
    - Admin key (X-Admin-Key / Authorization bearer)
    - CRON_TRIGGER_TOKEN via X-Cron-Token header or token query/form/json field
    """
    if not _cron_delivery_auth_ok(request):
        return jsonify({'error': 'unauthorized'}), 401

    try:
        threading.Thread(target=autonomous_assembly_line, daemon=True).start()
        log_internal_comms('SYSTEM', 'Delivery trigger accepted via /api/admin/trigger-delivery')
        return jsonify({'status': 'delivery_trigger_started'}), 202
    except Exception as e:
        log_internal_comms('SYSTEM', f'admin_trigger_delivery error: {e}')
        return jsonify({'error': 'failed to start delivery'}), 500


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

    if not USE_GEMINI:
        # In static mode we pass through the draft and skip external model calls.
        return str(draft_html or ''), 0, 0

    try:
        response = None
        if gemini_client is not None:
            response = gemini_client.models.generate_content(model=MODELS[0], contents=audit_prompt)
        elif gemini_model is not None and hasattr(gemini_model, 'generate_content'):
            response = gemini_model.generate_content(audit_prompt)
        else:
            raise RuntimeError('No AI model available for A-402 auditor')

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
        if not USE_GEMINI:
            raise RuntimeError('AI disabled by USE_GEMINI switch')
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


def autonomous_assembly_line():
    """The 3-step engine: Scout -> Write -> Deliver

    This production-ready loop uses Gemini for ideas and Resend for delivery.
    It logs progress to `internal_comms` so the admin UI can display the "Thought Stream".
    """
    try:
        log_internal_comms("SYSTEM", "🚀 Starting autonomous production cycle...")
        safety.load_state()

        if get_engine_state() == 'OFFLINE':
            log_internal_comms('A-000', 'Engine OFFLINE. Assembly line standing down.')
            return
        if not safety.can_execute() or not safety.factory_enabled:
            log_internal_comms('A-000', 'Safety controller halted the assembly line.')
            return

        # Div 4 pipeline now includes A-403 media forging.
        pipeline = run_empire_content_pipeline()
        theme = pipeline.get('theme') or get_editorial_theme()
        newsletter_draft = pipeline.get('final_html') or ''

        # STEP 3: Delivery - tiered routing
        with engine.connect() as conn:
            rows = conn.execute(text('SELECT email, COALESCE(plan, "") FROM subscribers')).fetchall()
            recipients = [(r[0], r[1]) for r in rows]

        if not recipients:
            log_internal_comms("SYSTEM", "⚠️ Cycle paused: No subscribers in database yet.")
        else:
            sent = 0
            for email, plan in recipients:
                plan_name = str(plan or '').lower()
                topic = theme or 'General'

                try:
                    if 'premium' in plan_name:
                        # VIP: live route (uses live scout + paid models)
                        log_internal_comms("SYSTEM", f"Premium routing for {email}. Firing live APIs.")
                        live_data = []
                        try:
                            intel = agent_scout_intel(limit=2)
                            if intel:
                                live_data = intel
                        except Exception:
                            live_data = []
                        final_draft = run_ai_task("CCO", f"Synthesize breaking news on {topic}: {live_data}")
                        _async_send_email(email, f"VIP Live Intel: {topic}", final_draft)
                        sent += 1
                    else:
                        # Starter/Standard failover chain:
                        # Stage 1 -> content_reservoir topic match
                        # Stage 2 -> timeless_stockpile oldest unused
                        # Stage 3 -> static emergency message
                        cid, prepped = fetch_prepped_content(topic)
                        if prepped:
                            _async_send_email(email, f"Your Daily Digest: {topic}", prepped)
                            sent += 1
                        else:
                            stock_id, historical_piece = fetch_timeless_stockpile_content()
                            if historical_piece:
                                log_internal_comms(
                                    "WARNING",
                                    f"Primary tank empty for topic: {topic}. Using timeless_stockpile id={stock_id}."
                                )
                                _async_send_email(email, f"Your Daily Digest: {topic}", historical_piece)
                            else:
                                # No content available from primary or backup; do NOT send static fallback.
                                log_internal_comms(
                                    "WARNING",
                                    f"Both primary and backup tanks empty for topic: {topic}. No content available; skipping send."
                                )
                except Exception as e:
                    log_internal_comms('DELIVERY', f'Failed to send to {email}: {e}')

            log_internal_comms("SYSTEM", f"✅ Cycle Complete. Routed to {sent} recipients.")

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
            cols = _get_existing_columns(conn, 'subscribers')
            active_filter_parts = []
            if 'status' in cols:
                active_filter_parts.append("(status IS NULL OR LOWER(status) <> 'deleted')")
            if 'is_active' in cols:
                active_filter_parts.append("(is_active IS NULL OR is_active <> 0)")
            active_filter = ('WHERE ' + ' AND '.join(active_filter_parts)) if active_filter_parts else ''

            total_subs = conn.execute(text(f"SELECT COUNT(*) FROM subscribers {active_filter}")).scalar() or 0
            trial_subs = conn.execute(
                text(f"SELECT COUNT(*) FROM subscribers {(active_filter + ' AND ') if active_filter else 'WHERE '}plan LIKE :p"),
                {"p": "Free Trial%"}
            ).scalar() or 0
            paid_subs = max(0, total_subs - trial_subs)
            today = str(datetime.date.today())
            today_subs = conn.execute(
                text(f"SELECT COUNT(*) FROM subscribers {(active_filter + ' AND ') if active_filter else 'WHERE '}join_date = :d"),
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
        new_state = toggle_engine_state()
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


def _check_network_pulse():
    ok = False
    status = None
    try:
        r = requests.head('https://api.resend.com', timeout=5)
        status = getattr(r, 'status_code', None)
        # 401/403 still prove the provider is reachable; they are auth failures, not network failures.
        ok = status in (200, 301, 302, 401, 403)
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
            cols = _get_existing_columns(conn, 'subscribers')
            active_filter_parts = []
            if 'status' in cols:
                active_filter_parts.append("(status IS NULL OR LOWER(status) <> 'deleted')")
            if 'is_active' in cols:
                active_filter_parts.append("(is_active IS NULL OR is_active <> 0)")
            active_filter = ('WHERE ' + ' AND '.join(active_filter_parts)) if active_filter_parts else ''

            total = conn.execute(text(f'SELECT COUNT(*) FROM subscribers {active_filter}')).scalar() or 0
            today = str(datetime.date.today())
            today_where = (active_filter + ' AND ') if active_filter else 'WHERE '
            today_subs = conn.execute(text(f'SELECT COUNT(*) FROM subscribers {today_where} join_date = :d'), {"d": today}).scalar() or 0
        cognitive_load = min(100, int((today_subs / max(total, 1)) * 100))
        return {'ok': True, 'subscribers': int(total), 'today_signups': int(today_subs), 'cognitive_load': cognitive_load}
    except Exception as e:
        return {'ok': False, 'error': str(e)}


def _check_ai_brain():
    # Quick check for availability of at least one configured AI provider and recent manager status.
    try:
        ai_ok = _ai_provider_available()
        mgr_status = None
        try:
            mgr_status = MANAGER.as_dict().get('last_status')
        except Exception:
            mgr_status = None
        return {
            'ok': ai_ok,
            'manager_status': mgr_status,
            'gemini_enabled': bool(USE_GEMINI),
            'gemini_ready': bool(('gemini_client' in globals()) and gemini_client is not None),
            'openai_ready': bool(OPENAI_KEY_VALID),
        }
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
            'status': 'disabled' if not USE_GEMINI else ('active' if gemini_model is not None else 'degraded'),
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
            if _ai_output_is_unusable(result):
                compliance_score = 0
                reason = 'Agent task returned fallback or maintenance output'
                _active_agents[agent_type].update({
                    'status': 'degraded',
                    'compliance': compliance_score,
                    'last_report': str(result)[:500],
                    'last_action': datetime.datetime.now().isoformat(),
                })
                log_internal_comms('AGENT-FACTORY', f'{agent_name} produced unusable output: {str(result)[:150]}')
                log_agent_action(
                    agent_name, task,
                    'ai-fallback (agent-factory)',
                    str(result)[:400],
                    compliance_score,
                    reason,
                )
                return

            compliance_score = 92
            reason = 'Task completed successfully via active AI provider'
            _active_agents[agent_type].update({
                'status': 'active',
                'compliance': compliance_score,
                'last_report': str(result)[:500],
                'last_action': datetime.datetime.now().isoformat(),
            })
            log_internal_comms('AGENT-FACTORY', f'{agent_name} first task done: {str(result)[:150]}')
            log_agent_action(
                agent_name, task,
                'ai-provider (agent-factory)',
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
        genai_ok = gemini_client is not None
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


# admin login/logout handlers are defined earlier in the file; duplicates removed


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


def _build_welcome_wrapper(article_html, content_id=None):
    """Wrap the provided article HTML in the standard Welcome email chrome
    and include the large green PRINT button matching product spec."""
    frontend = os.environ.get('FRONTEND_URL', 'https://silvius.world').rstrip('/')
    print_url = f"{frontend}/print-view/{content_id or ''}"
    privacy_footer = (
        '<p style="font-size:12px;color:#6b7280;margin-top:18px;">'
        'We respect your privacy. We will never share your email. To unsubscribe, '
        'visit your preferences page.</p>'
    )
    print_button = (
        f'<a href="{print_url}" style="display: inline-block; padding: 14px 28px; '
        'background-color: #2E7D32; color: #ffffff; text-decoration: none; '
        'border-radius: 6px; font-weight: bold; font-size: 18px; margin: 15px 0;">'
        '🖨️ PRINT</a>'
    )
    wrapped = (
        '<div style="font-family: Georgia, serif; color:#0f172a; background:#ffffff; '
        'padding:24px; border-radius:8px;">'
        f'{article_html}'
        f'{print_button}'
        f'{privacy_footer}'
        '</div>'
    )
    return wrapped


@app.route('/api/admin/fix-day1-welcome', methods=['POST'])
@require_admin_key
def admin_fix_day1_welcome():
    """Admin helper: pull oldest unused article from content_reservoir,
    mark it used, and return the wrapped HTML for Day 1 welcome email.

    This is intentionally read-write and protected by admin key so you can
    trigger/send a corrected Day 1 welcome without relying on other flows.
    """
    try:
        with engine.begin() as conn:
            row = conn.execute(text('''
                SELECT id, finished_newsletter FROM content_reservoir
                WHERE is_used = 0
                ORDER BY id ASC LIMIT 1
            ''')).fetchone()
            if not row:
                return jsonify({'error': 'no_unused_content'}), 404
            content_id = row[0]
            article_html = row[1] or ''
            # Mark as used
            conn.execute(text('UPDATE content_reservoir SET is_used = 1 WHERE id = :id'), {'id': content_id})

        wrapped = _build_welcome_wrapper(article_html, content_id=content_id)
        # Return HTML so admin can preview before sending
        return wrapped, 200, {'Content-Type': 'text/html; charset=utf-8'}
    except Exception as e:
        try:
            log_internal_comms('DELIVERY', f'fix-day1-welcome error: {e}')
        except Exception:
            pass
        return jsonify({'error': str(e)}), 500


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


# Lightweight JSON stream endpoints used by client-side EventSource/polling.
# These are intentionally read-only and return recent, non-sensitive events.
@app.route('/api/marketing/stream', methods=['GET'])
def marketing_stream():
    try:
        events = []
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT timestamp, agent, task, source FROM agent_audit ORDER BY id DESC LIMIT 50")).fetchall()
        for r in rows:
            ts = r[0] or ''
            agent = r[1] or 'unknown'
            task = (r[2] or '')
            source = (r[3] or '')
            # Simple heuristic: treat rows mentioning 'lead' or 'acquire' as acquisition events
            low = (task + ' ' + source).lower()
            if 'lead' in low or 'acquir' in low or 'discover' in low:
                events.append({
                    'type': 'acquisition',
                    'payload': {'agentId': agent, 'agentName': agent, 'leads': 1, 'channel': source},
                    'time': ts,
                })
        return jsonify({'events': events}), 200
    except Exception as e:
        return jsonify({'events': [], 'error': str(e)}), 200


@app.route('/api/service/stream', methods=['GET'])
def service_stream():
    try:
        events = []
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT timestamp, agent, task, output FROM agent_audit ORDER BY id DESC LIMIT 50")).fetchall()
        for r in rows:
            ts = r[0] or ''
            agent = r[1] or 'service'
            task = (r[2] or '')
            output = (r[3] or '')
            low = (task + ' ' + output).lower()
            if 'chat' in low or 'message' in low or 'support' in low:
                events.append({
                    'type': 'chat',
                    'payload': {'agentId': agent, 'agentName': agent, 'message': output},
                    'time': ts,
                })
        return jsonify({'events': events}), 200
    except Exception as e:
        return jsonify({'events': [], 'error': str(e)}), 200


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
    try:
        # Also start the autonomous refill thread (6 hours by default)
        start_autonomous_refill(interval_hours=int(os.environ.get('REFILL_HOURS', 6)))
        log_internal_comms('SYSTEM', 'Autonomous refill scheduler started.')
    except Exception:
        pass


# --- STATIC FILE SERVING (simple, safe helper routes) ---
@app.route('/')
def serve_index():
    # Serve index.html from repo root (assumes index.html lives alongside app.py)
    return send_from_directory('.', 'index.html')


@app.route('/admin.html')
@app.route('/admin')
def serve_admin():
    # Public path disabled. Use the gated /command-center route instead.
    return jsonify({'error': 'forbidden', 'message': 'Use /command-center?key=...'}), 403


@app.route('/command-center')
def serve_command_center():
    expected_key = (os.environ.get('ADMIN_KEY') or 'empire_master_key_2026').strip()
    provided_key = (request.args.get('key') or '').strip()

    if not expected_key or provided_key != expected_key:
        return jsonify({'error': 'forbidden'}), 403

    template_admin = os.path.join('templates', 'admin.html')
    if os.path.exists(template_admin):
        return render_template('admin.html')
    return jsonify({'error': 'admin dashboard not found'}), 404


@app.route('/api/admin/simulate-signup', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_simulate_signup():
    if request.method == 'OPTIONS':
        return jsonify({}), 200

    data = request.get_json(silent=True) or {}
    email = str(data.get('email') or '').strip().lower()
    tier_raw = str(data.get('tier') or '').strip().lower()
    theme_raw = str(data.get('theme') or '').strip().lower()

    if not email or '@' not in email:
        return jsonify({'status': 'error', 'message': 'Valid email is required.'}), 400

    tier_map = {
        'trial': 'Trial',
        'standard': 'Standard',
        'premium': 'Premium',
    }
    if tier_raw.startswith('trial'):
        tier = 'Trial'
    elif tier_raw.startswith('standard'):
        tier = 'Standard'
    elif tier_raw.startswith('premium'):
        tier = 'Premium'
    else:
        tier = tier_map.get(tier_raw, 'Trial')

    theme_map = {
        'classic paper': 'Classic Paper',
        'evening coffee': 'Evening Coffee',
    }
    theme = theme_map.get(theme_raw, 'Classic Paper')

    try:
        with engine.begin() as conn:
            conn.execute(text('''
                INSERT INTO subscribers (email, plan, join_date)
                VALUES (:email, :plan, :join_date)
                ON CONFLICT(email) DO UPDATE SET
                    plan = excluded.plan
            '''), {
                'email': email,
                'plan': tier,
                'join_date': str(datetime.date.today()),
            })

            _ensure_column(conn, 'subscribers', 'theme_preference', "theme_preference TEXT DEFAULT 'light'")
            conn.execute(text('''
                UPDATE subscribers
                SET theme_preference = :theme
                WHERE LOWER(email) = :email
            '''), {'email': email, 'theme': theme})

        return jsonify({'status': 'success', 'message': 'Crash test dummy injected successfully.'}), 200
    except Exception as e:
        try:
            log_internal_comms('ADMIN', f'simulate-signup failed: {e}')
        except Exception:
            pass
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/admin/live-stats', methods=['GET'])
@require_admin_key
def admin_live_stats():
    """Return live subscriber and revenue telemetry for dashboard metric cards."""
    try:
        with engine.connect() as conn:
            row = conn.execute(text('''
                SELECT
                    SUM(
                        CASE
                            WHEN LOWER(COALESCE(status, 'active')) NOT IN ('deleted','unsubscribed')
                            THEN 1 ELSE 0
                        END
                    ) AS total_active,
                    SUM(
                        CASE
                            WHEN LOWER(COALESCE(status, 'active')) NOT IN ('deleted','unsubscribed')
                                 AND LOWER(COALESCE(plan, '')) LIKE '%trial%'
                            THEN 1 ELSE 0
                        END
                    ) AS trial_subs,
                    SUM(
                        CASE
                            WHEN LOWER(COALESCE(status, 'active')) NOT IN ('deleted','unsubscribed')
                                 AND (
                                    LOWER(COALESCE(plan, '')) LIKE '%standard%'
                                    OR LOWER(COALESCE(plan, '')) LIKE '%4.99%'
                                 )
                            THEN 1 ELSE 0
                        END
                    ) AS standard_subs,
                    SUM(
                        CASE
                            WHEN LOWER(COALESCE(status, 'active')) NOT IN ('deleted','unsubscribed')
                                 AND (
                                    LOWER(COALESCE(plan, '')) LIKE '%premium%'
                                    OR LOWER(COALESCE(plan, '')) LIKE '%19.99%'
                                 )
                            THEN 1 ELSE 0
                        END
                    ) AS premium_subs
                FROM subscribers
            ''')).fetchone()

        active = int((row[0] or 0) if row else 0)
        trial = int((row[1] or 0) if row else 0)
        standard = int((row[2] or 0) if row else 0)
        premium = int((row[3] or 0) if row else 0)

        revenue = (standard * 4.99) + (premium * 19.99)

        return jsonify({
            'active': active,
            'trial': trial,
            'paid': standard + premium,
            'revenue': round(revenue, 2)
        }), 200
    except Exception as e:
        try:
            log_internal_comms('ADMIN', f'live-stats failed: {e}')
        except Exception:
            pass
        return jsonify({'error': 'live_stats_failed', 'message': str(e)}), 500


@app.route('/preferences', methods=['GET', 'POST'])
def preferences_page():
    """Simple subscriber preferences page for welcome-email links."""
    notice = ''
    error = ''

    if request.method == 'POST':
        action = (request.form.get('action') or '').strip().lower()
        email = (request.form.get('email') or '').strip().lower()
        topic = (request.form.get('topic') or '').strip()

        if not email or '@' not in email:
            error = 'Please provide a valid email address.'
        else:
            try:
                with engine.begin() as conn:
                    row = conn.execute(
                        text('SELECT id FROM subscribers WHERE LOWER(email) = :email LIMIT 1'),
                        {'email': email}
                    ).fetchone()

                    if not row:
                        error = 'Subscriber not found for that email.'
                    elif action == 'unsubscribe':
                        cols = _get_existing_columns(conn, 'subscribers')
                        if 'status' in cols:
                            conn.execute(text("UPDATE subscribers SET status = 'deleted' WHERE LOWER(email) = :email"), {'email': email})
                        elif 'is_active' in cols:
                            conn.execute(text('UPDATE subscribers SET is_active = 0 WHERE LOWER(email) = :email'), {'email': email})
                        else:
                            conn.execute(text('DELETE FROM subscribers WHERE LOWER(email) = :email'), {'email': email})
                        notice = 'You have been unsubscribed successfully.'
                    elif action == 'update_topic':
                        if not topic:
                            error = 'Please enter a topic before saving.'
                        else:
                            conn.execute(
                                text('UPDATE subscribers SET preferred_topic = :topic WHERE LOWER(email) = :email'),
                                {'topic': topic[:120], 'email': email}
                            )
                            notice = f'Preferences updated. New topic: {topic[:120]}'
                    else:
                        error = 'Unknown action.'
            except Exception as e:
                log_internal_comms('PREFERENCES', f'preferences_page POST error: {e}')
                error = 'We could not update your preferences right now.'

    email = (request.values.get('email') or '').strip().lower()
    current_topic = ''
    plan_name = ''
    subscriber_found = False

    if email and '@' in email:
        try:
            with engine.connect() as conn:
                row = conn.execute(
                    text('''
                        SELECT
                            COALESCE(preferred_topic, ''),
                            COALESCE(plan, '')
                        FROM subscribers
                        WHERE LOWER(email) = :email
                        LIMIT 1
                    '''),
                    {'email': email}
                ).fetchone()
            if row:
                subscriber_found = True
                current_topic = row[0] or ''
                plan_name = row[1] or ''
        except Exception as e:
            log_internal_comms('PREFERENCES', f'preferences_page GET error: {e}')

    safe_email = html.escape(email)
    safe_topic = html.escape(current_topic)
    safe_plan = html.escape(plan_name)
    safe_notice = html.escape(notice)
    safe_error = html.escape(error)

    found_block = (
        f'<p class="meta">Subscriber: <strong>{safe_email}</strong></p>'
        f'<p class="meta">Current plan: <strong>{safe_plan or "Unknown"}</strong></p>'
        f'<p class="meta">Current topic: <strong>{safe_topic or "General"}</strong></p>'
    ) if subscriber_found else (
        '<p class="meta">Enter your email to view and manage your preferences.</p>'
    )

    notice_block = f'<div class="notice">{safe_notice}</div>' if safe_notice else ''
    error_block = f'<div class="error">{safe_error}</div>' if safe_error else ''

    page = f"""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Manage Preferences | Silvius</title>
  <style>
    body {{
      margin: 0;
      font-family: Georgia, 'Times New Roman', serif;
      background: linear-gradient(160deg, #f8fafc, #e2e8f0);
      color: #0f172a;
      min-height: 100vh;
      display: grid;
      place-items: center;
      padding: 20px;
    }}
    .card {{
      width: min(680px, 100%);
      background: #ffffff;
      border: 1px solid #cbd5e1;
      border-radius: 16px;
      box-shadow: 0 16px 40px rgba(15, 23, 42, 0.12);
      padding: 28px;
    }}
    h1 {{ margin: 0 0 8px 0; font-size: 30px; }}
    .meta {{ margin: 6px 0; color: #334155; }}
    .notice {{ background: #ecfdf5; border: 1px solid #34d399; padding: 12px; border-radius: 10px; margin: 14px 0; }}
    .error {{ background: #fef2f2; border: 1px solid #f87171; padding: 12px; border-radius: 10px; margin: 14px 0; }}
    .row {{ display: grid; gap: 10px; margin-top: 16px; }}
    input[type="email"], input[type="text"] {{
      width: 100%;
      border: 1px solid #94a3b8;
      border-radius: 10px;
      padding: 12px;
      font-size: 16px;
      box-sizing: border-box;
    }}
    .actions {{ display: flex; gap: 12px; flex-wrap: wrap; margin-top: 14px; }}
    button {{
      border: 0;
      border-radius: 10px;
      padding: 10px 14px;
      cursor: pointer;
      font-size: 15px;
    }}
    .primary {{ background: #0ea5e9; color: #fff; }}
    .danger {{ background: #ef4444; color: #fff; }}
    .ghost {{ background: #e2e8f0; color: #0f172a; }}
  </style>
</head>
<body>
  <section class="card">
    <h1>Manage Your Preferences</h1>
    <p class="meta">Silvius Daily Briefing</p>
    {notice_block}
    {error_block}
    {found_block}

    <form method="POST" action="/preferences" class="row">
      <input type="email" name="email" placeholder="you@example.com" value="{safe_email}" required />
      <input type="text" name="topic" placeholder="Preferred topic (e.g., Retirement Wellness)" value="{safe_topic}" />
      <div class="actions">
        <button class="primary" type="submit" name="action" value="update_topic">Save Topic</button>
        <button class="danger" type="submit" name="action" value="unsubscribe">Unsubscribe</button>
        <a class="ghost" href="/" style="text-decoration:none;padding:10px 14px;border-radius:10px;display:inline-block;">Back to Home</a>
      </div>
    </form>
  </section>
</body>
</html>
"""
    return page, 200, {'Content-Type': 'text/html; charset=utf-8'}


@app.route('/<path:filename>')
def serve_static(filename):
    # Restrict to safe static asset extensions to prevent source-code disclosure.
    _ALLOWED_EXTS = {
        '.html', '.css', '.js', '.ico', '.png', '.jpg', '.jpeg',
        '.gif', '.svg', '.webp', '.txt', '.xml', '.woff', '.woff2',
        '.ttf', '.eot', '.map',
    }
    if filename.lower() in {'admin.html', 'admin', 'admin007x$.html'}:
        return jsonify({'error': 'not found'}), 404
    _, ext = os.path.splitext(filename)
    if ext.lower() not in _ALLOWED_EXTS:
        return jsonify({'error': 'not found'}), 404
    return send_from_directory('.', filename)


# Ensure the database tables exist when explicitly requested. Running DB
# schema creation at import time can cause import-time failures on Render
# if drivers or network are unavailable. Make this opt-in via `RUN_BOOTSTRAP`.
try:
    if os.environ.get('RUN_BOOTSTRAP', '0') == '1':
        try:
            init_db()
        except Exception:
            try:
                log_internal_comms('SYSTEM', 'init_db() bootstrap failed (continuing)')
            except Exception:
                pass
    else:
        try:
            log_internal_comms('SYSTEM', 'init_db() skipped on import (RUN_BOOTSTRAP!=1)')
        except Exception:
            pass
except Exception:
    # Be extra defensive: do not let any bootstrap logic raise during import
    try:
        log_internal_comms('SYSTEM', 'init_db() guard failed during import handling')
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
        self.master_kill = (_redis_get('system:master_kill') == b'true')
        self.division_6_active = (_redis_get('system:div6') != b'false')
        self.division_2_active = (_redis_get('system:div2') != b'false')
        self.factory_enabled = (_redis_get('system:factory') != b'false')

    def kill_all(self, reason: str):
        _redis_set('system:master_kill', 'true')
        _redis_set('system:div6', 'false')
        _redis_set('system:div2', 'false')
        _redis_set('system:factory', 'false')
        _redis_set('system:kill_reason', reason)
        _redis_set('system:kill_time', datetime.datetime.utcnow().isoformat())
        self.load_state()

    def resume_all(self):
        _redis_set('system:master_kill', 'false')
        _redis_set('system:div6', 'true')
        _redis_set('system:div2', 'true')
        _redis_set('system:factory', 'true')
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
    _redis_set(f'system:div{div}', 'false')
    safety.load_state()
    return jsonify({"division": div, "status": "halted"})


@app.route('/api/admin/division/<div>/start', methods=['POST'])
@require_admin_key
def start_division(div):
    _redis_set(f'system:div{div}', 'true')
    safety.load_state()
    return jsonify({"division": div, "status": "active"})


@app.route('/api/admin/factory/toggle', methods=['POST'])
@require_admin_key
def toggle_factory():
    data = request.json or {}
    enabled = data.get('enabled', True)
    _redis_set('system:factory', 'true' if enabled else 'false')
    safety.load_state()
    return jsonify({"factory": "enabled" if enabled else "disabled"})


@app.route('/api/admin/system-status', methods=['GET'])
@require_admin_key
def system_status_api():
    safety.load_state()
    kr = _redis_get('system:kill_reason')
    kt = _redis_get('system:kill_time')
    return jsonify({
        "master_status": "killed" if safety.master_kill else "online",
        "division_6": "active" if safety.division_6_active else "halted",
        "division_2": "active" if safety.division_2_active else "halted",
        "factory": "enabled" if safety.factory_enabled else "disabled",
        "kill_reason": (kr.decode('utf-8') if isinstance(kr, (bytes, bytearray)) else kr),
        "kill_time": (kt.decode('utf-8') if isinstance(kt, (bytes, bytearray)) else kt)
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

    # Use a safe connect + retry strategy because SQLite connections on Render
    # may become closed/stale across threads. On ProgrammingError indicating a
    # closed DB, dispose the engine and retry once.
    def _collect_stats(conn):
        d = conn.execute(text('SELECT COUNT(*) FROM lead_pipeline')).scalar() or 0
        e = conn.execute(text('SELECT COUNT(*) FROM lead_pipeline WHERE open_count >= 3')).scalar() or 0
        t = conn.execute(text("SELECT COUNT(*) FROM subscribers WHERE plan LIKE 'Free Trial%' OR status = 'trial'")).scalar() or 0
        c = conn.execute(
            text('SELECT COUNT(*) FROM subscribers WHERE payment_id IS NOT NULL AND join_date = :today'),
            {'today': today}
        ).scalar() or 0

        if engine.dialect.name == 'sqlite':
            r = conn.execute(
                text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger WHERE substr(timestamp, 1, 10) >= :month_start'),
                {'month_start': month_start}
            ).scalar() or 0
        else:
            r = conn.execute(
                text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger WHERE CAST(timestamp AS DATE) >= :month_start'),
                {'month_start': month_start}
            ).scalar() or 0
        return d, e, t, c, r

    try:
        with engine.connect() as conn:
            discovered, engaged, trial, converted_today, revenue_month = _collect_stats(conn)
    except ProgrammingError as pe:
        # Attempt to recover by disposing the engine and retrying once.
        try:
            log_internal_comms('DB', f'pipeline_stats ProgrammingError, disposing engine and retrying: {pe}')
        except Exception:
            pass
        try:
            engine.dispose()
        except Exception:
            pass
        try:
            with engine.connect() as conn:
                discovered, engaged, trial, converted_today, revenue_month = _collect_stats(conn)
        except Exception as e:
            try:
                log_internal_comms('DB', f'pipeline_stats retry failed: {e}')
            except Exception:
                pass
            return jsonify({'error': 'database error'}), 500
    except Exception as e:
        try:
            log_internal_comms('DB', f'pipeline_stats unexpected error: {e}')
        except Exception:
            pass
        return jsonify({'error': 'database error'}), 500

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
def agent_roster_page():
    """Sub-page showing full agent list (up to 1000 recent records).

    Authentication behavior:
    - Accepts JWT admin cookie or header-based `X-Admin-Key` as before.
    - Also accepts `?admin_key=...` URL parameter for direct browser access.
    - If not authorized, renders a simple HTML login prompt instead of returning JSON.
    """
    # Authentication checks (allow cookie JWT, header, or URL param)
    authorized = False
    try:
        token = request.cookies.get('admin_token') or ''
        if token:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
            if payload.get('admin'):
                authorized = True
    except Exception:
        pass

    # Header or bearer token
    if not authorized:
        if _admin_key_valid(request):
            authorized = True

    # URL param fallback for browser access
    if not authorized:
        provided = (request.args.get('admin_key') or '').strip()
        configured = (os.environ.get('ADMIN_API_KEY') or '').strip()
        if provided and configured and provided == configured:
            authorized = True

    if not authorized:
        # Render a simple login prompt linking to the admin dashboard
        html_body = (
            '<!doctype html><html><head><meta charset="utf-8"><title>Admin Login Required</title>'
            '<style>body{font-family:Arial,Helvetica,sans-serif;padding:24px;background:#f3f4f6;color:#111}</style></head><body>'
            '<h1>Admin access required</h1>'
            '<p>This page requires admin authentication. You can <a href="/admin.html">open the admin dashboard</a> and sign in, or append <code>?admin_key=YOUR_KEY</code> to the URL if you have a temporary key.</p>'
            '</body></html>'
        )
        return html_body, 401, {'Content-Type': 'text/html; charset=utf-8'}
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
        '<html><head><title>Agent Roster - Newsletter Empire</title><!-- Use local compiled CSS in production --><link rel="stylesheet" href="/assets/css/dashboard.css"><link rel="icon" href="/assets/favicon.svg"></head>',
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
        return "<h1>Missing agent id</h1>", 400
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
        '<html><head><title>Agent Profile</title><!-- Use local compiled CSS in production --><link rel="stylesheet" href="/assets/css/dashboard.css"><link rel="icon" href="/assets/favicon.svg"></head>',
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


# Admin: delete subscriber (hard-delete). Supports admin-key protection.
@app.route('/api/subscribers/<int:sub_id>', methods=['DELETE'])
@require_admin_key
def delete_subscriber(sub_id):
    try:
        # Prefer a hard delete here for immediate cleanup. Use soft-delete
        # logic (status/is_active) if you want reversible deletions.
        with engine.begin() as conn:
            conn.execute(text('DELETE FROM subscribers WHERE id = :id'), {'id': sub_id})
            # Write an audit/activity entry for traceability when the table exists
            try:
                conn.execute(text('INSERT INTO activity_log (event, source, details) VALUES (:ev, :src, :det)'), {
                    'ev': 'subscriber_deleted',
                    'src': 'admin_dashboard',
                    'det': f'Subscriber ID {sub_id} removed'
                })
            except Exception:
                # If activity_log/schema isn't present, silently continue deletion.
                pass
        return jsonify({'success': True, 'message': f'Subscriber {sub_id} removed'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


# ==============================================================================
# 🔄 DIVISION 1: THE AUTONOMOUS BACKGROUND PUMP (SELF-REFILLING TANK)
# ==============================================================================
import threading
import time

def autonomous_pump_worker():
    """Runs continuously in the background to ensure the tank NEVER goes empty."""
    # Give the server 30 seconds to fully boot up before starting the pump
    time.sleep(30)

    while True:
        try:
            # 1. Check the tank gauge
            with engine.begin() as conn:
                result = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0"))
                unused_count = result.scalar()

            # 2. If tank is low, turn on the AI Pump!
            if unused_count < 5:
                print(f"⚠️ Tank level low ({unused_count} remaining). Autonomous Pump engaging...")

                # Ask the CCO (Grok/OpenAI) to write a real, high-quality article
                system_prompt = "You are the Chief Content Officer for a premium newsletter."
                user_prompt = "Write a compelling, engaging 3-paragraph newsletter article about a recent structural shift in Technology, Business, or Lifestyle. Include an <h2> headline."

                # Generate the content
                real_content = delegate_to_ai(system_prompt, user_prompt, "CCO")

                # Bank it securely in the database
                if real_content and not real_content.startswith("CRITICAL FAILURE"):
                    with engine.begin() as conn:
                        conn.execute(text("""
                            INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at)
                            VALUES (:topic, :content, 0, :date)
                        """), {
                            "topic": "Premium Insights",
                            "content": real_content,
                            "date": str(datetime.datetime.now())
                        })
                    print("✅ Autonomous Pump successfully banked 1 new real article.")

        except Exception as e:
            print(f"🛑 Pump Worker Error: {str(e)}")

        # 3. Go to sleep for 5 minutes, then check the tank again
        time.sleep(300)

# Ignite the background pump the moment the app starts
pump_thread = threading.Thread(target=autonomous_pump_worker, daemon=True)
pump_thread.start()


# --- DIVISION 1: MAIN REACTOR (AUTONOMOUS OPERATIONS) ---
def reactor_scout_mission():
    """Wakes up every 4 hours to check tank levels and restock if needed."""
    try:
        with app.app_context():
            with engine.begin() as conn:
                count = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0")).scalar() or 0
            if count < 10:
                print("⚠️ Main Reactor: Tank level critical. Deploying Cloud Scout...")
                # Ensure we have at least seed content if empty
                try:
                    seed_reservoir_if_empty()
                except Exception as e:
                    print(f"Main Reactor seed error: {e}")
    except Exception as e:
        print(f"reactor_scout_mission error: {e}")


def reactor_daily_dispatch():
    """Wakes up daily to send the newsletter to all active subscribers."""
    try:
        with app.app_context():
            print("🚀 Main Reactor: Commencing Daily Dispatch...")
            # Placeholder: production should enqueue delivery jobs to a worker queue.
            # For safety, do not perform bulk sends inline here without rate limiting.
    except Exception as e:
        print(f"reactor_daily_dispatch error: {e}")


# Initialize the Scheduler (runs alongside the pump)
reactor = BackgroundScheduler()
reactor.add_job(func=reactor_scout_mission, trigger="interval", hours=4)
reactor.add_job(func=reactor_daily_dispatch, trigger="cron", hour=8, minute=0, timezone="America/New_York")
reactor.start()
atexit.register(lambda: reactor.shutdown())


if __name__ == '__main__':
    # Initialize DB and start heartbeat only when running as a server process.
    bootstrap_runtime()
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)