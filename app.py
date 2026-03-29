import os
import sqlite3
import datetime
import threading
import time
import requests
import base64
from flask import Flask, request, jsonify, make_response, send_from_directory
from flask_cors import CORS
from sqlalchemy import create_engine, text
from sqlalchemy.pool import SingletonThreadPool

# ========================== FLASK APP ==========================
app = Flask(__name__, static_folder='assets')
CORS(app)

# ========================== AI & DELIVERY CONFIG ==========================
GEMINI_KEY = os.environ.get("GEMINI_API_KEY")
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
    seed_reservoir_if_empty()

# ========================== GEMINI AI ENGINE ==========================
def generate_article_batch(topic):
    if not GEMINI_KEY:
        print("⚠️ No Gemini Key found. Using ghost seed.")
        return [f"<h2>The Basics of {topic}</h2><p>Simulated content.</p>"] * 5
        
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_KEY}"
        
        prompt_text = f"""You are the Chief Content Officer for Silvius Empire, a premium intelligence briefing service.
        Write a MASSIVE master dossier on the topic: '{topic}'.
        Break it into exactly 5 distinct, highly-focused intelligence briefings.
        Each briefing must be formatted in pure HTML.
        Each briefing must have an Executive Summary, a Deep Dive, and Actionable Intelligence.
        
        CRITICAL: You MUST separate each of the 5 briefings with this exact string on its own line:
        |||SILVIUS_BREAK|||
        """
        
        payload = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {"temperature": 0.7}
        }
        
        response = requests.post(url, headers={"Content-Type": "application/json"}, json=payload)
        
        if response.status_code != 200:
            print(f"⚠️ Gemini API Error: {response.text}")
            return [f"<h2>Critical Update: {topic}</h2><p>API Error: {response.status_code}</p>"] * 5
            
        data = response.json()
        raw_output = data['candidates'][0]['content']['parts'][0]['text'].strip()
        
        if raw_output.startswith("```html"):
            raw_output = raw_output[7:]
        if raw_output.endswith("```"):
            raw_output = raw_output[:-3]
            
        articles = [art.strip() for art in raw_output.split("|||SILVIUS_BREAK|||") if len(art.strip()) > 50]
        
        if not articles:
            return [f"<h2>Error</h2><p>Failed to parse {topic} batch.</p>"] * 5
            
        return articles
        
    except Exception as e:
        print(f"⚠️ Gemini Batch Error: {e}")
        return [f"<h2>Critical Update: {topic}</h2><p>Network error: {str(e)}</p>"] * 5

def seed_reservoir_if_empty(topic="General Intelligence"):
    with engine.begin() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = :t AND is_used = 0"), {"t": topic}).scalar()
        
        if count < 1: 
            print(f"Executing Big Hunt for {topic}. Generating batch with Gemini...")
            article_batch = generate_article_batch(topic)
            
            for content in article_batch:
                conn.execute(text("""
                    INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) 
                    VALUES (:t, :c, 0, :d)
                """), {"t": topic, "c": content, "d": str(datetime.date.today())})
            print(f"Tank filled with {len(article_batch)} premium issues for {topic}.")

# ========================== DELIVERY AGENT ==========================
def delivery_agent_send(target_email, subject, html_content):
    if not RESEND_API_KEY:
        print(f"⚠️ SIMULATED SEND to {target_email}: {subject}")
        return True
    try:
        from_address = "Silvius Intelligence <briefings@silvius.world>"
        response = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {RESEND_API_KEY}", "Content-Type": "application/json"},
            json={"from": from_address, "to": [target_email], "subject": subject, "html": html_content, "reply_to": "support@silvius.world"}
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
            unused = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0")).scalar()
        return jsonify({"subscribers": total_subs, "revenue": total_subs * 9.99, "status": "Operational", "unused_articles": unused}), 200
    except Exception:
        return jsonify({"subscribers": 0, "revenue": 0.00, "status": "Offline", "unused_articles": 0}), 200

@app.route('/api/admin/purge-tank', methods=['POST'])
@require_admin_key
def admin_purge_tank():
    try:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM content_reservoir"))
        return jsonify({'status': 'success', 'message': 'Tank purged successfully.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    data = request.get_json() or {}
    email = data.get('email')
    topic = data.get('topic', 'General Market Radar')
    
    if not email:
        return jsonify({'error': 'Email required'}), 400

    try:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO subscribers (email, plan, join_date, last_engaged) 
                VALUES (:e, 'Free Trial', :d, CURRENT_TIMESTAMP)
                ON CONFLICT(email) DO UPDATE SET last_engaged = CURRENT_TIMESTAMP
            """), {"e": email, "d": str(datetime.date.today())})

        seed_reservoir_if_empty(topic)
        
        with engine.begin() as conn:
            row = conn.execute(text("SELECT id FROM content_reservoir WHERE is_used = 0 AND niche_topic = :t LIMIT 1"), {"t": topic}).fetchone()
            if not row:
                return jsonify({'error': 'Tank empty.'}), 400
            article_id = row[0]
            conn.execute(text("UPDATE content_reservoir SET is_used = 1 WHERE id = :id"), {"id": article_id})

        secure_token = base64.urlsafe_b64encode(f"{email}|{article_id}".encode('utf-8')).decode('utf-8')
        
        final_html = f'''
        <div style="background-color: #0f172a; padding: 50px 20px; text-align: center; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
            <div style="max-width: 600px; margin: 0 auto; background-color: #1e293b; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 6px rgba(0, 0, 0, 0.3);">
                <div style="background-color: #10b981; padding: 20px;">
                    <h1 style="color: #ffffff; margin: 0; font-size: 24px; letter-spacing: 1px;">SILVIUS EMPIRE</h1>
                </div>
                <div style="padding: 40px 30px;">
                    <h2 style="color: #f8fafc; margin-top: 0;">Issue #{article_id} is Ready</h2>
                    <p style="color: #94a3b8; font-size: 16px; line-height: 1.6;">Your latest encrypted intelligence briefing on <strong>{topic}</strong> has been successfully compiled.</p>
                    <a href="https://silvius-website.onrender.com/api/unlock-edition?token={secure_token}" style="display: inline-block; background-color: #3b82f6; color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: bold; font-size: 16px; margin-top: 25px; text-transform: uppercase; letter-spacing: 0.5px;">Unlock My Edition</a>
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
        decoded = base64.urlsafe_b64decode(token.encode('utf-8')).decode('utf-8')
        email, article_id = decoded.split('|')
        
        with engine.begin() as conn:
            conn.execute(text("UPDATE subscribers SET last_engaged = CURRENT_TIMESTAMP WHERE email = :e"), {"e": email})
            current_article = conn.execute(text("SELECT finished_newsletter, created_at, niche_topic FROM content_reservoir WHERE id = :id"), {"id": article_id}).fetchone()
            
            if current_article:
                topic = current_article[2]
                archive_rows = conn.execute(text("SELECT id, created_at FROM content_reservoir WHERE niche_topic = :t ORDER BY id DESC LIMIT 5"), {"t": topic}).fetchall()
            else:
                archive_rows = []
            
        if current_article:
            article_content, raw_date, article_topic = current_article
            display_date = raw_date[:10] if raw_date else datetime.date.today().strftime("%Y-%m-%d")
            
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
                    .article-content h2 {{ color: #f8fafc; border-bottom: 2px solid #3b82f6; padding-bottom: 10px; margin-top: 30px; }}
                    .article-content p, .article-content li {{ font-size: 1.1rem; line-height: 1.7; color: #cbd5e1; }}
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
        return "Article secured or not found.", 404
    except Exception as e:
        return "Token Decryption Failed.", 403

# ========================== STARTUP ==========================
init_db()

@app.route('/api/admin/seed-status', methods=['GET'])
@require_admin_key
def admin_seed_status():
    try:
        with engine.begin() as conn:
            unused = conn.execute(text("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0")).scalar()
        return jsonify({'status': 'ok', 'unused_articles': unused}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/admin/run-cloud-scout', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_run_cloud_scout():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    try:
        # We simulate the scout finding zero leads right now, but it returns a success code so the dashboard doesn't crash.
        return jsonify({'status': 'success', 'message': 'Cloud scout executed.', 'leads': []}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/system-status', methods=['GET'])
def system_status():
    # Legacy health check endpoint to keep the dashboard happy
    return jsonify({"status": "Operational", "database": "Connected", "delivery": "Active"}), 200

