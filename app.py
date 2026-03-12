import os
import datetime
import threading
import time
from functools import wraps
from flask import Flask, request, jsonify
from flask_cors import CORS
from square import Square
import requests
from bs4 import BeautifulSoup
from sqlalchemy import create_engine, text

# 1. INITIALIZE ENGINE
app = Flask(__name__)
CORS(app)

# --- THE EDITORIAL MANDATE (The Newsletter Subject) ---
DEFAULT_EDITORIAL_THEME = "Artificial Intelligence & Business Automation"
DATABASE_PATH = "empire_customers.db"

# Load both AI providers from environment
OPENAI_KEY = os.environ.get("OPENAI_API_KEY")
GROK_KEY = os.environ.get("GROK_API_KEY")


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

# Initialize Square Client
from square.environment import SquareEnvironment

square_env = os.environ.get("SQUARE_ENV", "sandbox").lower()
square_client = Square(
    token=os.environ.get('SQUARE_ACCESS_TOKEN'),
    environment=SquareEnvironment.PRODUCTION if square_env == "production" else SquareEnvironment.SANDBOX
)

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


def _chat_with(api_key, api_base, model, system_prompt, user_prompt):
    endpoint = f"{api_base.rstrip('/')}/chat/completions"
    response = requests.post(
        endpoint,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=45,
    )
    response.raise_for_status()
    data = response.json()
    return data["choices"][0]["message"]["content"]


def delegate_to_ai(system_prompt, user_prompt, role="Worker"):
    """Try Grok first; fallback to OpenAI."""
    if GROK_KEY:
        try:
            return _chat_with(
                GROK_KEY,
                "https://api.x.ai/v1",
                "grok-2-latest",
                system_prompt,
                user_prompt,
            )
        except Exception as grok_err:
            log_internal_comms("SYSTEM", f"GROK fallback triggered for {role}: {grok_err}")

    if OPENAI_KEY:
        fallback_model = "gpt-4o-mini"
        try:
            return _chat_with(
                OPENAI_KEY,
                "https://api.openai.com/v1",
                fallback_model,
                system_prompt,
                user_prompt,
            )
        except Exception as openai_err:
            return f"CRITICAL FAILURE: Both Grok and OpenAI failed for {role}. ({openai_err})"

    return f"CRITICAL FAILURE: No AI API keys configured for {role}."


def _admin_key_valid(req):
    configured = os.environ.get("ADMIN_API_KEY")
    if not configured:
        return True

    header_key = req.headers.get("X-Admin-Key", "").strip()
    auth_header = req.headers.get("Authorization", "")
    bearer_key = ""
    if auth_header.lower().startswith("bearer "):
        bearer_key = auth_header.split(" ", 1)[1].strip()
    return header_key == configured or bearer_key == configured


def require_admin_key(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not _admin_key_valid(request):
            return jsonify({"error": "unauthorized"}), 401
        return func(*args, **kwargs)

    return wrapper

# 2. DATABASE SETUP
def get_db_connection():
    return sqlite3.connect(DATABASE_PATH)


def get_editorial_theme():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM settings WHERE key = ?", ("editorial_theme",))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else DEFAULT_EDITORIAL_THEME


def set_editorial_theme(theme):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''
        INSERT INTO settings (key, value)
        VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        ''',
        ("editorial_theme", theme),
    )
    conn.commit()
    conn.close()


def init_db():
    conn = sqlite3.connect('empire_customers.db')
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            plan TEXT,
            payment_id TEXT,
            join_date TEXT
        )
    ''')
    conn.commit()
    conn.close()

# 3. SQUARE WEBHOOK
@app.route('/square-webhook', methods=['POST'])
def square_webhook():
    data = request.json
    if data and data.get('type') == 'payment.updated':
        payment_data = data['data']['object']['payment']
        if payment_data['status'] == 'COMPLETED':
            print(f"💰 SUCCESSFUL SQUARE PAYMENT: {payment_data['id']}")
            conn = sqlite3.connect('empire_customers.db')
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO subscribers (email, payment_id, join_date)
                VALUES (?, ?, ?)
            ''', ("NewCustomer@example.com", payment_data['id'], str(datetime.date.today())))
            conn.commit()
            conn.close()
    return jsonify({"status": "received"}), 200

# 4. FREE TRIAL HELPER
@app.route('/start-trial', methods=['POST'])
def start_trial():
    try:
        data = request.json or {}
        email = (data.get('email') or '').strip().lower()
        if not email:
            return jsonify({"error": "Email required"}), 400

        expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
        
        conn = sqlite3.connect('empire_customers.db')
        cursor = conn.cursor()
        cursor.execute("SELECT id FROM subscribers WHERE email = ?", (email,))
        if cursor.fetchone():
            return jsonify({"error": "You've already used your trial, buddy!"}), 400
            
        cursor.execute('''
            INSERT INTO subscribers (email, plan, join_date)
            VALUES (?, ?, ?)
        ''', (email, f"Free Trial (Expires: {expiry})", str(datetime.date.today())))
        conn.commit()
        conn.close()
        return jsonify({"status": "Success", "message": "Trial activated! Check your inbox."}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 5. DASHBOARD STATS
@app.route('/api/stats', methods=['GET'])
def get_stats():
    conn = sqlite3.connect('empire_customers.db')
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM subscribers")
    total_subs = cursor.fetchone()[0]
    conn.close()
    return jsonify({
        "subscribers": total_subs,
        "revenue": total_subs * 9.99,
        "status": "Operational"
    }), 200

if __name__ == '__main__':
    init_db()
    heartbeat_thread = threading.Thread(target=office_heartbeat, daemon=True)
    heartbeat_thread.start()
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)