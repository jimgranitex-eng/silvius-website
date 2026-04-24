import os
from sqlalchemy import create_engine
import datetime
import threading
import time
import subprocess
import sys

# Ensure a module-level `app` is exportable for gunicorn (origin_app:app).
# Prefer to reuse the canonical `app` from `app.py` used by tests and utilities.
try:
    from app import app
except Exception:
    # If import fails (avoid breaking imports during static analysis),
    # define a lightweight Flask app as a fallback so gunicorn can start.
    from flask import Flask
    app = Flask(__name__)


# Application version for frontend visibility
VERSION = os.environ.get("APP_VERSION", "1.0.5 - Stabilization Alpha")
EXECUTION_MODE = os.environ.get('EXECUTION_MODE', 'REAL').strip().upper()

# WARNING: For production safety, this flag is deliberately hardcoded to False here
# to ensure we do not accidentally simulate deliveries in production. To re-enable
# simulation for local development, change this constant explicitly in source.
SIMULATE_DELIVERY = False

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
    gemini_client = genai.Client(api_key=GEMINI_KEY) if (USE_GEMINI and GEMINI_KEY) else None
except Exception:
    gemini_client = None

# Legacy compatibility handle used in a few places.
gemini_model = None

# --- FAILOVER MATRIX ---
# Models to try in order (Plan A, Plan B)
MODELS = ["gemini-2.5-flash", "gemini-2.5-pro"]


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
engine = create_engine(DATABASE_URL, pool_pre_ping=True, future=True)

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
    "MANAGER": "You are the Operations Manager for Silvius Empire. Audit work quality, direct recovery plans, and keep delivery and compliance disciplined.",
    "SCOUT": "You are a Lead Generation Specialist. Find high-value conversations and potential prospects.",
    "SUCCESS": "You are the Onboarding Specialist. Make trial users feel welcomed and see clear value fast."
}

# --- AUTOPILOT STATE ---
autopilot_active = False
heartbeat_thread_started = False


# ==========================================
# FRONTEND ROUTING (HTML SERVING)
# ==========================================
import os
from flask import send_from_directory, redirect

@app.route('/')
def serve_index():
    """Serve the main landing page at the root URL."""
    base_dir = os.path.abspath(os.path.dirname(__file__))
    nested_dir = os.path.join(base_dir, 'silvius-website')

    # Prefer the nested folder (created by nested clone) if it contains the file
    if os.path.exists(os.path.join(nested_dir, 'index.html')):
        return send_from_directory(nested_dir, 'index.html')
    return send_from_directory(base_dir, 'index.html')


# Public admin UI route: support legacy /admin and /command-center paths
@app.route('/admin')
@app.route('/command-center')
def serve_admin():
    base_dir = os.path.abspath(os.path.dirname(__file__))
    nested_dir = os.path.join(base_dir, 'silvius-website')

    # Prefer nested clone copy if present
    if os.path.exists(os.path.join(nested_dir, 'admin.html')):
        return send_from_directory(nested_dir, 'admin.html')

    # Serve template-based admin UI if present under templates/
    templates_path = os.path.join(base_dir, 'templates')
    if os.path.exists(os.path.join(templates_path, 'admin.html')):
        return send_from_directory(templates_path, 'admin.html')

    # Fall back to root admin.html if present
    if os.path.exists(os.path.join(base_dir, 'admin.html')):
        return send_from_directory(base_dir, 'admin.html')

    return "Not Found", 404


@app.route('/admin.html')
@app.route('/admin.hmtl')
def admin_redirect():
    # Keep legacy links working by redirecting to canonical /admin
    return redirect('/admin')


@app.route('/<path:filename>.html')
def serve_static_html(filename):
    """Serve admin.html, vip_portal.html, and other static .html files.

    This rule deliberately requires the `.html` suffix in the URL so it
    doesn't accidentally match API endpoints like `/start-trial` which must
    be handled by dedicated routes (POST/OPTIONS). Matching only explicit
    `*.html` paths avoids returning 405 Method Not Allowed for POSTs to
    API endpoints when a catch-all route would otherwise claim the path.
    """
    base_dir = os.path.abspath(os.path.dirname(__file__))
    nested_dir = os.path.join(base_dir, 'silvius-website')

    filename = f"{filename}.html"

    # Check nested folder first (where nested clone places files)
    if os.path.exists(os.path.join(nested_dir, filename)):
        return send_from_directory(nested_dir, filename)

    # Fallback to repository root
    if os.path.exists(os.path.join(base_dir, filename)):
        return send_from_directory(base_dir, filename)

    return "Not Found", 404
