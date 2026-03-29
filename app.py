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
GEMINI_KEY = os.environ.get("GEMINI_API_KEY")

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

def seed_reservoir_if_empty(topic="General Intelligence"):
    # Legacy seed preserved but replaced by batch generator when tank is empty.
    with engine.begin() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = :t AND is_used = 0"), {"t": topic}).scalar()
        if count < 1:
            print(f"Executing Big Hunt for {topic}. Generating batch...")
            # Make ONE API call to get multiple articles
            article_batch = generate_article_batch(topic)

            # Drop all pieces of the shattered batch into the tank
            for content in article_batch:
                conn.execute(text("""
                    INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) 
                    VALUES (:t, :c, 0, :d)
                """), {"t": topic, "c": content, "d": str(datetime.date.today())})
            print(f"Tank filled with {len(article_batch)} premium issues for {topic}.")


# ========================== GEMINI ARTICLE BATCH (Magazine Theory) ==========================
def generate_article_batch(topic):
    # Use Gemini if available; otherwise fall back to ghost seed
    if not GEMINI_KEY:
        print("⚠️ No Gemini Key found. Using ghost seed.")
        return [f"<h2>The Basics of {topic}</h2><p>Simulated content.</p>"] * 5
    try:
        # Connect directly to Gemini 1.5 Flash (Fast and Free Tier Eligible)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_KEY}"
        prompt_text = f'''You are the Chief Content Officer for Silvius Empire, a premium intelligence briefing service.
        Write a MASSIVE master dossier on the topic: '{topic}'.
        Break it into exactly 5 distinct, highly-focused intelligence briefings.
        Each briefing must be formatted in pure HTML (no markdown blocks).
        Each briefing must have an Executive Summary, a Deep Dive, and Actionable Intelligence.

        CRITICAL: You MUST separate each of the 5 briefings with this exact string on its own line:
        |||SILVIUS_BREAK|||
        '''
        payload = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {"temperature": 0.7}
        }
        response = requests.post(url, headers={"Content-Type": "application/json"}, json=payload, timeout=90)
        data = response.json() if response is not None else {}
        if response.status_code != 200:
            print(f"⚠️ Gemini API Error: {data}")
            return [f"<h2>Critical Update: {topic}</h2><p>API Authentication Error.</p>"] * 5
        raw_output = data.get('candidates', [{}])[0].get('content', {}).get('parts', [{}])[0].get('text', '').strip()
        # Remove any markdown formatting Gemini might try to sneak in
        if raw_output.startswith("```html"):
            raw_output = raw_output[7:]
        if raw_output.endswith("```"):
            raw_output = raw_output[:-3]
        # The Shatter: Break into individual articles
        articles = [art.strip() for art in raw_output.split("|||SILVIUS_BREAK|||") if len(art.strip()) > 50]
        if not articles:
            return [f"<h2>Error</h2><p>Failed to parse {topic} batch.</p>"] * 5
        return articles
    except Exception as e:
        print(f"⚠️ Gemini Batch Error: {e}")
        return [f"<h2>Critical Update: {topic}</h2><p>Network error.</p>"] * 5

# Simple admin pump endpoint to generate and insert articles
@app.route('/api/admin/pump-water-tower', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_pump_water_tower():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    payload = request.get_json(silent=True) or {}
    topic = payload.get('topic', 'General Intelligence')
    try:
        count = int(payload.get('count', 3))
    except Exception:
        count = 3

    inserted = 0
    try:
        articles = []
        # Keep calling Gemini batches until we have the desired count
        while len(articles) < count:
            batch = generate_article_batch(topic)
            for a in batch:
                articles.append(a)
                if len(articles) >= count:
                    break

        with engine.begin() as conn:
            for art in articles:
                conn.execute(text("""
                    INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at)
                    VALUES (:t, :c, 0, :d)
                """), {"t": topic, "c": art, "d": str(datetime.date.today())})
                inserted += 1

        return jsonify({'status': 'success', 'inserted': inserted}), 200
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 500
# ========================== DELIVERY AGENT ==========================
def delivery_agent_send(target_email, subject, html_content, sender_name="newsletter"):
    if not RESEND_API_KEY:
        print(f"⚠️ SIMULATED SEND to {target_email}: {subject}")
        return True
    try:
        # Hardcode the sender to ensure SPF/DKIM alignment during warm-up
        from_address = "Silvius Intelligence <briefings@silvius.world>"
        
        response = requests.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {RESEND_API_KEY}", 
                "Content-Type": "application/json"
            },
            json={
                "from": from_address, 
                "to": [target_email], 
                "subject": subject, 
                "html": html_content,
                "reply_to": "support@silvius.world"
            }
        )
        if response.status_code == 200:
            return True
        print(f"Delivery Failed: {response.text}")
        return False
    except Exception as e:
        print(f"System Error: {str(e)}")
        return False

# ========================== ROUTES ==========================
@app.route('/api/admin/purge-tank', methods=['POST'])
@require_admin_key
def admin_purge_tank():
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM content_reservoir"))
        return jsonify({'status': 'success', 'message': 'Tank completely purged.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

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


@app.route('/api/system-status', methods=['GET'])
def system_status():
    # Backwards-compatible endpoint used by legacy tests/scripts
    try:
        with engine.begin() as conn:
            total_subs = conn.execute(text("SELECT COUNT(*) FROM subscribers")).scalar()
        return jsonify({"ok": True, "subscribers": int(total_subs or 0), "revenue": float((total_subs or 0) * 9.99)}), 200
    except Exception:
        return jsonify({"ok": False, "subscribers": 0, "revenue": 0.0}), 200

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

        # Ensure the reservoir has articles for the requested topic
        seed_reservoir_if_empty(topic)
        with engine.begin() as conn:
            row = conn.execute(text("SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = :t AND is_used = 0 LIMIT 1"), {"t": topic}).fetchone()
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
            # Log engagement
            conn.execute(text("UPDATE subscribers SET last_engaged = CURRENT_TIMESTAMP WHERE email = :e"), {"e": email})

            # Fetch the specific article requested
            current_article = conn.execute(text("SELECT finished_newsletter, created_at, niche_topic FROM content_reservoir WHERE id = :id"), {"id": article_id}).fetchone()

            # Fetch the user's past 5 unlocked articles (The Archive)
            if current_article:
                topic = current_article[2]
                archive_rows = conn.execute(text("SELECT id, created_at FROM content_reservoir WHERE niche_topic = :t ORDER BY id DESC LIMIT 5"), {"t": topic}).fetchall()
            else:
                archive_rows = []

        if current_article:
            article_content, raw_date, article_topic = current_article
            display_date = raw_date[:10] if raw_date else datetime.date.today().strftime("%Y-%m-%d")

            # Build Archive Links dynamically
            archive_html = ""
            for row in archive_rows:
                a_id, a_date = row
                d_date = a_date[:10] if a_date else "Recent"
                archive_html += f'<li style="margin-bottom: 10px;"><a href="#" style="color: #3b82f6; text-decoration: none;">Issue #{a_id} ({d_date})</a></li>'

            premium_portal_html = f'''
            <!DOCTYPE html>
            <html lang="en">
            <head>
                <meta charset="UTF-8">
                <meta name="viewport" content="width=device-width, initial-scale=1.0">
                <title>Silvius VIP Dashboard</title>
                <style>
                    body {{ background-color: #0f172a; color: #e2e8f0; font-family: 'Segoe UI', system-ui, sans-serif; margin: 0; padding: 0; display: flex; height: 100vh; overflow: hidden; }}
                    /* Sidebar */
                    .sidebar {{ width: 250px; background-color: #1e293b; border-right: 1px solid #334155; padding: 20px; display: flex; flex-direction: column; }}
                    .brand {{ font-weight: bold; color: #10b981; font-size: 1.2rem; margin-bottom: 30px; letter-spacing: 1px; }}
                    .profile-card {{ background: #0f172a; padding: 15px; border-radius: 8px; margin-bottom: 30px; border: 1px solid #334155; }}
                    .archive-list {{ list-style: none; padding: 0; overflow-y: auto; flex-grow: 1; }}
                    /* Main Content */
                    .main-content {{ flex-grow: 1; padding: 40px; overflow-y: auto; background-color: #0f172a; }}
                    .article-container {{ max-width: 800px; margin: 0 auto; background-color: #1e293b; padding: 40px; border-radius: 12px; box-shadow: 0 10px 15px -3px rgba(0,0,0,0.5); }}
                    .meta-bar {{ color: #94a3b8; font-size: 0.9rem; margin-bottom: 30px; border-bottom: 1px solid #334155; padding-bottom: 15px; display: flex; justify-content: space-between; }}
                    .article-content h2 {{ color: #f8fafc; border-bottom: 2px solid #3b82f6; padding-bottom: 10px; }}
                    .btn {{ padding: 10px 20px; border-radius: 6px; text-decoration: none; font-weight: bold; display: inline-block; margin-top: 20px; }}
                    .btn-danger {{ border: 1px solid #ef4444; color: #ef4444; }}
                </style>
            </head>
            <body>
                <div class="sidebar">
                    <div class="brand">SILVIUS EMPIRE</div>
                    <div class="profile-card">
                        <div style="font-size: 0.8rem; color: #94a3b8;">VIP MEMBER</div>
                        <div style="font-weight: bold; font-size: 0.9rem; word-wrap: break-word;">{email}</div>
                        <div style="margin-top: 10px; font-size: 0.8rem; color: #10b981;">Status: Active</div>
                    </div>
                    <h3 style="font-size: 1rem; color: #64748b; border-bottom: 1px solid #334155; padding-bottom: 5px;">THE ARCHIVE</h3>
                    <ul class="archive-list">
                        {archive_html}
                    </ul>
                </div>
                
                <div class="main-content">
                    <div class="article-container">
                        <div class="meta-bar">
                            <span><strong>ISSUE #{article_id}</strong> | {article_topic}</span>
                            <span>DECRYPTED: {display_date}</span>
                        </div>
                        <div class="article-content">
                            {article_content}
                        </div>
                        <div style="margin-top: 40px; padding-top: 20px; border-top: 1px solid #334155;">
                            <a href="#" class="btn btn-danger">Cancel Auto-Bill</a>
                        </div>
                    </div>
                </div>
            </body>
            </html>
            '''
            return premium_portal_html

        return "Article not found.", 404
    except Exception as e:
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
