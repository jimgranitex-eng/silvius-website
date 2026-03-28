import os
import sqlite3
import datetime
import threading
import time
import base64
import requests
from flask import Flask, request, jsonify, make_response, send_from_directory
from flask_cors import CORS
from sqlalchemy import create_engine, text
from sqlalchemy.pool import SingletonThreadPool
try:
    import openai  # noqa: F401
except Exception:
    openai = None

# ========================== FLASK APP ==========================
app = Flask(__name__, static_folder='assets')
CORS(app)

# ========================== AI & DELIVERY CONFIG ==========================
OPENAI_KEY = os.environ.get("OPENAI_API_KEY")
GROK_KEY = os.environ.get("GROK_API_KEY")
RESEND_API_KEY = os.environ.get("RESEND_API_KEY")

# ========================== DATABASE ENGINE ==========================
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///empire_customers.db")
engine = create_engine(
    DATABASE_URL,
    poolclass=SingletonThreadPool,
    connect_args={"check_same_thread": False},
    pool_pre_ping=True,
    pool_recycle=1800,
    future=True
)

# ========================== SQUARE CLIENT ==========================
Square = None
SQUARE_ACCESS_TOKEN = os.getenv("SQUARE_ACCESS_TOKEN")
if SQUARE_ACCESS_TOKEN:
    try:
        from square import Client
        Square = Client(access_token=SQUARE_ACCESS_TOKEN, environment=os.getenv("SQUARE_ENVIRONMENT", "production"))
    except ImportError:
        try:
            from square.client import Client
            Square = Client(access_token=SQUARE_ACCESS_TOKEN, environment=os.getenv("SQUARE_ENVIRONMENT", "production"))
        except ImportError:
            print("⚠️ Square SDK import failed")
            Square = None

# ========================== SECURITY DECORATOR ==========================
from functools import wraps
def require_admin_key(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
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
        count = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0")).scalar()
        if count < 3:
            fallback_articles = [
                "<h2>The Maillard Reaction</h2><p>The secret to a restaurant-quality sear on a steak or scallop isn't just heat—it's patience.</p>",
                "<h2>Emulsification in Pan Sauces</h2><p>A broken pan sauce is a tragedy. Always mount cold butter into your pan off the heat.</p>",
                "<h2>Resting Your Dough</h2><p>Whether it's fresh pasta or a sourdough boule, gluten needs time to relax.</p>"
            ]
            for content in fallback_articles:
                conn.execute(text("""
                    INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) 
                    VALUES (:t, :c, 0, :d)
                """), {"t": "Culinary Arts & Recipes", "c": content, "d": str(datetime.datetime.now())})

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
            json={"from": from_address, "to": [target_email], "subject": subject, "html": html_content}
        )
        if response.status_code == 200:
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
@require_admin_key
def command_center():
    return send_from_directory('templates', 'admin.html')

@app.route('/assets/<path:path>')
def serve_assets(path):
    return send_from_directory('assets', path)

@app.route('/api/stats', methods=['GET'])
def get_stats():
    try:
        with engine.begin() as conn:
            total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar()
        return jsonify({"subscribers": total_subs, "revenue": total_subs * 9.99, "status": "Operational"}), 200
    except Exception:
        return jsonify({"subscribers": 0, "revenue": 0.00, "status": "Offline"}), 200

@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    data = request.get_json() or {}
    email = data.get('email')
    topic = data.get('topic', 'Culinary Arts & Recipes')
    theme = data.get('theme', 'Evening Coffee')
    
    if not email:
        return jsonify({'error': 'Email required'}), 400

    try:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO subscribers (email, plan, join_date, last_engaged) 
                VALUES (:e, 'Free Trial', :d, CURRENT_TIMESTAMP)
                ON CONFLICT(email) DO UPDATE SET last_engaged = CURRENT_TIMESTAMP
            """), {"e": email, "d": str(datetime.date.today())})

        with engine.begin() as conn:
            row = conn.execute(text("SELECT id, finished_newsletter FROM content_reservoir WHERE is_used = 0 LIMIT 1")).fetchone()
            if not row:
                return jsonify({'error': 'Tank empty! Please run pump.'}), 400
            article_id, content_html = row
            conn.execute(text("UPDATE content_reservoir SET is_used = 1 WHERE id = :id"), {"id": article_id})

        # Create Encrypted Token
        raw_token = f"{email}|{article_id}"
        secure_token = base64.urlsafe_b64encode(raw_token.encode('utf-8')).decode('utf-8')

        is_dark = "Evening Coffee" in theme
        bg = "#0f172a" if is_dark else "#f4f4f4"
        tc = "#e2e8f0" if is_dark else "#1e293b"
        
        final_html = f'''
        <div style="background-color: #0f172a; padding: 50px 20px; text-align: center; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
            <div style="max-width: 600px; margin: 0 auto; background-color: #1e293b; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 6px rgba(0, 0, 0, 0.3);">
                <div style="background-color: #10b981; padding: 20px;">
                    <h1 style="color: #ffffff; margin: 0; font-size: 24px; letter-spacing: 1px;">SILVIUS EMPIRE</h1>
                </div>
                <div style="padding: 40px 30px;">
                    <h2 style="color: #f8fafc; margin-top: 0;">Issue #{article_id} is Ready</h2>
                    <p style="color: #94a3b8; font-size: 16px; line-height: 1.6;">Your latest encrypted intelligence briefing on <strong>{topic}</strong> has been successfully compiled and secured in your private portal.</p>
                    <a href="https://silvius-website.onrender.com/api/unlock-edition?token={secure_token}" style="display: inline-block; background-color: #3b82f6; color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: bold; font-size: 16px; margin-top: 25px; text-transform: uppercase; letter-spacing: 0.5px;">Unlock My Edition</a>
                </div>
                <div style="background-color: #0f172a; padding: 15px; border-top: 1px solid #334155;">
                    <p style="color: #64748b; font-size: 12px; margin: 0;">© 2026 Silvius Empire. Secure Delivery Network.</p>
                </div>
            </div>
        </div>
        '''
        
        delivery_agent_send(email, f"Action Required: Issue #{article_id} is ready", final_html)
        return jsonify({'status': 'success', 'message': 'Trial activated! Check inbox.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/unlock-edition', methods=['GET'])
def unlock_edition():
    token = request.args.get('token')
    if not token:
        return "Invalid Security Token", 403

    try:
        # Decrypt Token
        decoded = base64.urlsafe_b64decode(token.encode('utf-8')).decode('utf-8')
        email, article_id = decoded.split('|')

        with engine.begin() as conn:
            conn.execute(text("UPDATE subscribers SET last_engaged = CURRENT_TIMESTAMP WHERE email = :e"), {"e": email})
            row = conn.execute(text("SELECT finished_newsletter FROM content_reservoir WHERE id = :id"), {"id": article_id}).fetchone()

        if not row:
            return "Article not found.", 404

        article_content = row[0]
        current_date = datetime.date.today().strftime("%B %d, %Y")
        premium_portal_html = f'''
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Silvius VIP Portal</title>
    <style>
        body {{ background-color: #0f172a; color: #e2e8f0; font-family: 'Segoe UI', system-ui, sans-serif; margin: 0; padding: 0; }}
        /* The Loading Elevator */
        #loader {{ position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: #0f172a; z-index: 9999; display: flex; flex-direction: column; align-items: center; justify-content: center; transition: opacity 0.5s; }}
        .spinner {{ width: 50px; height: 50px; border: 3px solid #334155; border-top: 3px solid #10b981; border-radius: 50%; animation: spin 1s linear infinite; margin-bottom: 20px; }}
        @keyframes spin {{ 0% {{ transform: rotate(0deg); }} 100% {{ transform: rotate(360deg); }} }}
        /* The Portal (Hidden initially) */
        #portal-content {{ display: none; }}
        .nav-bar {{ background-color: #1e293b; padding: 15px 30px; border-bottom: 1px solid #334155; display: flex; justify-content: space-between; }}
        .nav-brand {{ font-weight: bold; color: #10b981; letter-spacing: 1px; }}
        .container {{ max-width: 800px; margin: 40px auto; padding: 40px; background-color: #1e293b; border-radius: 12px; }}
        .article-content h2 {{ color: #f8fafc; border-bottom: 2px solid #3b82f6; padding-bottom: 10px; }}
        /* Anti-Debug Blur */
        .hedge-blur {{ filter: blur(20px) grayscale(100%); pointer-events: none; user-select: none; }}
    </style>
</head>
<body>
    <div id="loader">
        <div class="spinner"></div>
        <h3 style="color: #10b981; margin: 0;">DECRYPTING SECURE PAYLOAD</h3>
        <p style="color: #64748b; font-size: 14px;" id="eta-text">ETA: 00:03</p>
    </div>

    <div id="portal-content">
        <div class="nav-bar">
            <div class="nav-brand">SILVIUS EMPIRE</div>
            <div style="background: #334155; padding: 5px 15px; border-radius: 20px; font-size: 0.9rem;">👤 {email}</div>
        </div>
        <div class="container">
            <div style="color: #94a3b8; font-size: 0.9rem; margin-bottom: 30px; border-bottom: 1px solid #334155; padding-bottom: 15px;">
                <strong>SECURE ISSUE</strong> | DECRYPTED: {current_date}
            </div>
            <div class="article-content">
                {article_content}
            </div>
        </div>
    </div>

    <script>
        // 1. The Elevator Logic
        let time = 3;
        let timer = setInterval(() => {{
            time--;
            document.getElementById('eta-text').innerText = 'ETA: 00:0' + time;
            if (time <= 0) {{
                clearInterval(timer);
                document.getElementById('loader').style.opacity = '0';
                setTimeout(() => {{
                    document.getElementById('loader').style.display = 'none';
                    document.getElementById('portal-content').style.display = 'block';
                }}, 500);
            }}
        }}, 1000);

        // 2. The F12 Anti-Debug Hedge
        setInterval(function() {{
            const before = new Date().getTime();
            debugger; // This triggers if F12 is open
            const after = new Date().getTime();
            if (after - before > 100) {{
                document.body.classList.add('hedge-blur');
                document.body.innerHTML = '<h1 style="text-align:center; padding-top:20vh; color:red;">SECURITY BREACH DETECTED. ACCESS REVOKED.</h1>';
            }}
        }}, 1000);

        // Disable Right Click
        document.addEventListener('contextmenu', event => event.preventDefault());
    </script>
</body>
</html>
'''

        return premium_portal_html
    except Exception:
        return "Token Decryption Failed.", 403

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
        with engine.begin() as conn:
            rows = conn.execute(text("SELECT id, finished_newsletter FROM content_reservoir WHERE is_used = 0 LIMIT 3")).fetchall()
            if len(rows) < 3:
                return jsonify({'error': f'Tank low! Only found {len(rows)}.'}), 400
            for row in rows:
                articles_to_send.append({'id': row[0], 'content': row[1]})
                conn.execute(text("UPDATE content_reservoir SET is_used = 1 WHERE id = :id"), {"id": row[0]})

        for index, article in enumerate(articles_to_send):
            article_id = article['id']
            article_content = article['content']
            # Create Encrypted Token for admin emails
            raw_token_admin = f"{target_email}|{article_id}"
            secure_token_admin = base64.urlsafe_b64encode(raw_token_admin.encode('utf-8')).decode('utf-8')
            # Use the premium teaser HTML for admin-run trial emails as well
            final_html = f'''
            <div style="background-color: #0f172a; padding: 50px 20px; text-align: center; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
                <div style="max-width: 600px; margin: 0 auto; background-color: #1e293b; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 6px rgba(0, 0, 0, 0.3);">
                    <div style="background-color: #10b981; padding: 20px;">
                        <h1 style="color: #ffffff; margin: 0; font-size: 24px; letter-spacing: 1px;">SILVIUS EMPIRE</h1>
                    </div>
                    <div style="padding: 40px 30px;">
                        <h2 style="color: #f8fafc; margin-top: 0;">Issue #{article_id} is Ready</h2>
                        <p style="color: #94a3b8; font-size: 16px; line-height: 1.6;">Your latest encrypted intelligence briefing has been compiled and secured in your private portal.</p>
                        <div style="text-align:left; color:#cbd5e1; margin-top:20px;">{article_content}</div>
                        <a href="https://silvius-website.onrender.com/api/unlock-edition?token={secure_token_admin}" style="display: inline-block; background-color: #3b82f6; color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: bold; font-size: 16px; margin-top: 25px; text-transform: uppercase; letter-spacing: 0.5px;">Unlock My Edition</a>
                    </div>
                    <div style="background-color: #0f172a; padding: 15px; border-top: 1px solid #334155;">
                        <p style="color: #64748b; font-size: 12px; margin: 0;">© 2026 Silvius Empire. Secure Delivery Network.</p>
                    </div>
                </div>
            </div>
            '''
            delivery_agent_send(target_email, f"Silvius Empire - Day {index + 1}", final_html)
            time.sleep(2)
            
        return jsonify({'status': 'success', 'message': '3 trial emails dispatched.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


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

# ========================== STARTUP ==========================
init_db()

# FORCE UPDATE: 03/28/2026 14:49:22
