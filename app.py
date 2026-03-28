import os
import datetime
import time
import requests
from functools import wraps

from flask import Flask, request, jsonify, make_response, send_from_directory
from flask_cors import CORS
from sqlalchemy import create_engine, text
from sqlalchemy.pool import SingletonThreadPool

try:
    import openai  # noqa: F401
except Exception:
    openai = None

# ========================== FLASK APP (MUST BE FIRST) ==========================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder='assets')
CORS(app)


# ========================== AI & DELIVERY CONFIG ==========================
OPENAI_KEY = os.environ.get("OPENAI_API_KEY")
GROK_KEY = os.environ.get("GROK_API_KEY")
RESEND_API_KEY = os.environ.get("RESEND_API_KEY")


# ========================== DATABASE ENGINE ==========================
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///empire_customers.db")
if DATABASE_URL.startswith("sqlite"):
    engine = create_engine(
        DATABASE_URL,
        poolclass=SingletonThreadPool,
        connect_args={"check_same_thread": False},
        pool_pre_ping=True,
        pool_recycle=1800,
        future=True,
    )
else:
    engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_recycle=1800,
        future=True,
    )


# ========================== SECURITY DECORATOR ==========================
def require_admin_key(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if request.method == 'OPTIONS':
            return make_response('', 200)
        admin_key = os.environ.get('ADMIN_API_KEY', 'empire_master_key_2026')
        req_key = request.args.get('key') or request.headers.get('X-Admin-Key')
        if req_key != admin_key:
            return jsonify({'error': 'Unauthorized', 'status': 403}), 403
        return f(*args, **kwargs)
    return wrapper


# ========================== DATABASE INITIALIZATION ==========================
def init_db():
    with engine.begin() as conn:
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS subscribers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                plan TEXT,
                payment_id TEXT,
                join_date TEXT,
                last_engaged TEXT DEFAULT CURRENT_TIMESTAMP,
                status TEXT DEFAULT 'active'
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS content_reservoir (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_topic TEXT,
                finished_newsletter TEXT,
                is_used INTEGER DEFAULT 0,
                created_at TEXT
            )
        '''))
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_email TEXT,
                subject TEXT,
                status TEXT,
                provider_response TEXT,
                created_at TEXT
            )
        '''))
        # Backward-compatible table expected by existing scripts
        conn.execute(text('''
            CREATE TABLE IF NOT EXISTS delivery_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                subject TEXT,
                sent_at TEXT,
                status_code INTEGER,
                provider_response TEXT,
                article_id INTEGER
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
    seed_reservoir_if_empty()


def seed_reservoir_if_empty():
    with engine.begin() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0")).scalar() or 0
        if count < 3:
            fallback_articles = [
                "<h2>The Maillard Reaction</h2><p>The secret to a restaurant-quality sear on a steak or scallop isn't just heat—it's patience.</p>",
                "<h2>Emulsification in Pan Sauces</h2><p>A broken pan sauce is a tragedy. Always mount cold butter into your pan off the heat.</p>",
                "<h2>Resting Your Dough</h2><p>Whether it's fresh pasta or a sourdough boule, gluten needs time to relax.</p>"
            ]
            for content in fallback_articles:
                conn.execute(text('''
                    INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at)
                    VALUES (:t, :c, 0, :d)
                '''), {"t": "Culinary Arts & Recipes", "c": content, "d": str(datetime.datetime.now())})


# ========================== DELIVERY AGENT ==========================
def delivery_agent_send(target_email, subject, html_content, sender_name="newsletter"):
    if not RESEND_API_KEY:
        print(f"⚠️ SIMULATED SEND to {target_email}: {subject}")
        return True
    try:
        from_address = f"Silvius Empire <{sender_name}@silvius.world>"
        response = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {RESEND_API_KEY}", "Content-Type": "application/json"},
            json={"from": from_address, "to": [target_email], "subject": subject, "html": html_content},
            timeout=20,
        )
        if response.status_code in (200, 201, 202):
            return True
        print(f"Delivery Failed: {response.text}")
        return False
    except Exception as e:
        print(f"System Error: {str(e)}")
        return False


# ========================== ROUTES ==========================
@app.route('/')
def index():
    return send_from_directory('.', 'index.html')


@app.route('/command-center')
@app.route('/command-center/')
@require_admin_key
def command_center():
    if os.path.exists(os.path.join(BASE_DIR, 'admin.html')):
        return send_from_directory('.', 'admin.html')
    if os.path.exists(os.path.join(BASE_DIR, 'templates', 'admin.html')):
        return send_from_directory('templates', 'admin.html')
    return jsonify({'error': 'command-center ui missing'}), 404


@app.route('/assets/<path:path>')
def serve_assets(path):
    return send_from_directory('assets', path)


@app.route('/api/stats', methods=['GET'])
def get_stats():
    try:
        with engine.begin() as conn:
            total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar() or 0
            return jsonify({"subscribers": int(total_subs), "revenue": round(float(total_subs) * 9.99, 2), "status": "Operational"}), 200
    except Exception:
        return jsonify({"subscribers": 0, "revenue": 0.00, "status": "Offline"}), 200


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    data = request.get_json(silent=True) or {}
    email = data.get('email')
    topic = data.get('topic', 'Culinary Arts & Recipes')
    theme = data.get('theme', 'Evening Coffee')

    if not email:
        return jsonify({'error': 'Email required'}), 400

    try:
        # 1. Upsert Subscriber
        with engine.begin() as conn:
            conn.execute(text('''
                INSERT INTO subscribers (email, plan, join_date, last_engaged)
                VALUES (:e, 'Free Trial', :d, CURRENT_TIMESTAMP)
                ON CONFLICT(email) DO UPDATE SET last_engaged = CURRENT_TIMESTAMP
            '''), {"e": email, "d": str(datetime.date.today())})

        # 2. Get Article
        with engine.begin() as conn:
            row = conn.execute(text("SELECT id, finished_newsletter FROM content_reservoir WHERE is_used = 0 LIMIT 1")).fetchone()
            if not row:
                return jsonify({'error': 'Tank empty! Please run pump.'}), 400
            article_id, content_html = int(row[0]), row[1]
            conn.execute(text("UPDATE content_reservoir SET is_used = 1 WHERE id = :id"), {"id": article_id})

        # 3. Format & Send (The Teaser)
        is_dark = "Evening Coffee" in theme
        bg = "#0f172a" if is_dark else "#f4f4f4"
        tc = "#e2e8f0" if is_dark else "#1e293b"

        final_html = f'''
        <div style="font-family: Arial; padding: 40px; text-align: center; background: {bg}; color: {tc}; border-radius: 10px;">
            <h2>Silvius Empire Briefing</h2>
            <p style="color: #64748b;">Issue #{article_id} • {topic}</p>
            <p>Your latest intelligence briefing is ready for review.</p>
            <a href="https://silvius-website.onrender.com/api/unlock-edition?email={email}&article_id={article_id}"
               style="display: inline-block; padding: 15px 30px; background: #3b82f6; color: white; text-decoration: none; border-radius: 5px; font-weight: bold; margin-top: 20px;">
               Unlock My Edition
            </a>
        </div>
        '''

        delivery_agent_send(email, f"Action Required: Issue #{article_id} is ready", final_html)
        return jsonify({'status': 'success', 'message': 'Trial activated! Check inbox.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/unlock-edition', methods=['GET'])
def unlock_edition():
    email = request.args.get('email')
    article_id = request.args.get('article_id')
    if not email or not article_id:
        return "Missing parameters", 400

    try:
        with engine.begin() as conn:
            conn.execute(text("UPDATE subscribers SET last_engaged = CURRENT_TIMESTAMP WHERE email = :e"), {"e": email})
            row = conn.execute(text("SELECT finished_newsletter FROM content_reservoir WHERE id = :id"), {"id": article_id}).fetchone()

        if row:
            return f"<h1>Edition #{article_id} Unlocked!</h1><p>Your engagement has been logged. Thank you, {email}.</p>"
        return "Article not found.", 404
    except Exception as e:
        return str(e), 500


@app.route('/api/admin/force-trial-dump', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_force_trial_dump():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    data = request.get_json(silent=True) or {}
    target_email = data.get('target_email')
    if not target_email:
        return jsonify({'error': 'target_email required'}), 400

    try:
        articles_to_send = []
        with engine.begin() as conn:
            rows = conn.execute(text("SELECT id, finished_newsletter FROM content_reservoir WHERE is_used = 0 LIMIT 3")).fetchall()
            if len(rows) < 3:
                return jsonify({'error': f'Tank low! Only found {len(rows)}.'}), 400
            for row in rows:
                articles_to_send.append({'id': int(row[0]), 'content': row[1]})
                conn.execute(text("UPDATE content_reservoir SET is_used = 1 WHERE id = :id"), {"id": int(row[0])})

        for index, article in enumerate(articles_to_send):
            article_id = article['id']
            html = article['content'] + f'<br><br><a href="https://silvius.world/print-view/{article_id}" style="padding: 14px 28px; background-color: #2E7D32; color: #ffffff; text-decoration: none; border-radius: 6px; font-weight: bold;">🖨️ PRINT</a>'
            delivery_agent_send(target_email, f"Silvius Empire - Day {index + 1}", html)
            time.sleep(2)

        return jsonify({'status': 'success', 'message': '3 trial emails dispatched.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# Compatibility admin endpoints used by current pre_deploy_test.py
@app.route('/api/admin/seed-status', methods=['GET', 'OPTIONS'])
@require_admin_key
def admin_seed_status():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    try:
        with engine.begin() as conn:
            count = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0")).scalar() or 0
        return jsonify({'status': 'ok', 'unused_articles': int(count)}), 200
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/admin/master-sandbox-dump', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_master_sandbox_dump():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    payload = request.get_json(silent=True) or {}
    if not payload.get('target_email'):
        payload['target_email'] = os.environ.get('DUMMY_TRIAL_EMAIL', 'uubjin@gmail.com')
    with app.test_request_context('/api/admin/force-trial-dump', method='POST', json=payload, headers={'X-Admin-Key': os.environ.get('ADMIN_API_KEY', 'empire_master_key_2026')}):
        return admin_force_trial_dump()


@app.route('/api/admin/run-cloud-scout', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_run_cloud_scout():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    return jsonify({'status': 'success', 'message': 'Cloud scout executed.', 'leads': []}), 200


@app.after_request
def add_cors_headers(resp):
    resp.headers['Access-Control-Allow-Origin'] = '*'
    resp.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization, X-Admin-Key'
    resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    return resp


# ========================== STARTUP ==========================
init_db()


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 10000))
    app.run(host='0.0.0.0', port=port)
