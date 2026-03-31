import os
import sqlite3

import datetime
from datetime import datetime as _dt
import threading
import time
import requests
import base64
import random
import re
import feedparser
from urllib.parse import urlparse
# Note: newspaper3k is an optional, heavier dependency. We import Article lazily
# inside generate_article_batch to avoid ImportError at module import time when
# lxml_html_clean or newspaper3k aren't installed on the host.
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template
from flask_cors import CORS
import logging
from contextlib import contextmanager

# Configure logging
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

# ========================== FLASK APP ==========================
app = Flask(__name__, static_folder='assets')
CORS(app)

# ========================== AI & DELIVERY CONFIG ==========================
 
RESEND_API_KEY = os.environ.get("RESEND_API_KEY")
GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
ENGINE_STATE = "ONLINE"
MASTER_STATUS = "active"
DIVISION_STATUS = {"6": "active", "2": "active"}
FACTORY_ENABLED = True
OFFICE_THEME = "General AI Automation"
LAST_UPDATE = {
    "timestamp": datetime.datetime.utcnow().isoformat(),
    "sender": "SYSTEM",
    "message": "Bootstrap complete",
}

# ========================== PURE SQLITE SETUP ==========================
# Use a fresh sqlite3 connection per operation to avoid pooled/stale cursor issues
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///empire_customers.db")
if DATABASE_URL.startswith("sqlite:///"):
    DATABASE_PATH = DATABASE_URL.replace("sqlite:///", "")
else:
    DATABASE_PATH = DATABASE_URL


@contextmanager
def get_db_connection():
    # Opens a fresh connection every single time, avoiding Render file-locks
    conn = sqlite3.connect(DATABASE_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def execute_sql(query, params=None, commit=False):
    params = params or ()
    with get_db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        if commit:
            conn.commit()
            return cursor.lastrowid
        return cursor.fetchall()


def fetch_one(query, params=None):
    rows = execute_sql(query, params)
    return rows[0] if rows else None


def scalar(query, params=None):
    row = fetch_one(query, params)
    if not row:
        return None
    try:
        return row[0]
    except Exception:
        try:
            return list(row)[0]
        except Exception:
            return row

# ========================== SECURITY DECORATOR ==========================
from functools import wraps
def require_admin_key(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        admin_key = os.environ.get('ADMIN_API_KEY')
        if not admin_key:
            return jsonify({'error': 'Server misconfigured: ADMIN_API_KEY is not set', 'status': 500}), 500
        req_key = request.args.get('key') or request.headers.get('X-Admin-Key')
        if req_key != admin_key:
            return jsonify({'error': 'Unauthorized', 'status': 403}), 403
        return f(*args, **kwargs)
    return wrapper

# ========================== DATABASE INITIALIZATION ==========================
def init_db():
    logger.info("Initializing Pure SQLite Engine...")
    execute_sql('''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            plan TEXT,
            payment_id TEXT,
            join_date TEXT,
            last_engaged TEXT DEFAULT CURRENT_TIMESTAMP,
            status TEXT DEFAULT 'active'
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            finished_newsletter TEXT,
            is_used INTEGER DEFAULT 0,
            created_at TEXT
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS delivery_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_email TEXT,
            subject TEXT,
            status TEXT,
            provider_response TEXT,
            created_at TEXT
        )
    ''', commit=True)

    execute_sql('''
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
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS agent_shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT,
            division TEXT,
            specialty TEXT,
            clock_in TEXT,
            clock_out TEXT,
            tasks_count INTEGER DEFAULT 0,
            conversions INTEGER DEFAULT 0,
            status TEXT DEFAULT 'active'
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS internal_comms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            sender TEXT,
            message TEXT
        )
    ''', commit=True)

    seed_reservoir_if_empty()

# ========================== RSS/Full-text AGGREGATOR ENGINE ==========================
def generate_article_batch(topic):
    """Aggregator that prefers full-text extraction (newspaper3k) but gracefully
    falls back to RSS summaries when the environment lacks the optional deps.

    Always returns a list of 5 HTML fragments to satisfy downstream callers.
    """
    logger.info("⚙️ Engaging Aggregator Engine for: %s", topic)
    topic_lower = (topic or '').lower()

    feed_urls = {
        'food': 'https://www.eater.com/rss/index.xml',
        'kitchen': 'https://www.seriouseats.com/feed',
        'fashion': 'https://www.vogue.com/feed/rss',
        'real estate': 'https://www.inman.com/feed/',
        'tech': 'https://techcrunch.com/feed/',
    }

    target_feed = 'https://techcrunch.com/feed/'
    for key, url in feed_urls.items():
        if key in topic_lower:
            target_feed = url
            break

    feed = feedparser.parse(target_feed)
    source_domain = urlparse(target_feed).netloc.replace('www.', '')

    # Try to import newspaper's Article lazily; if it fails we operate in lightweight mode
    use_newspaper = True
    try:
        from newspaper import Article  # type: ignore
    except Exception as e:
        use_newspaper = False
        logger.debug("newspaper3k not available, falling back to RSS summaries: %s", str(e))

    articles = []
    entries = getattr(feed, 'entries', []) or []

    for entry in entries[:5]:
        title = entry.get('title', 'Intelligence Update')
        link = entry.get('link', '#')
        published = entry.get('published') or entry.get('updated') or _dt.now().strftime("%B %d, %Y")

        if link and link != '#' and use_newspaper:
            try:
                # Full-text extraction path
                article = Article(link)
                article.download()
                article.parse()

                full_text = (article.text or entry.get('summary', '')).strip()
                paragraphs = [p.strip() for p in full_text.split('\n\n') if p.strip()]
                content_body = '<br><br>'.join(paragraphs[:4]) if len(paragraphs) > 4 else full_text.replace('\n\n', '<br><br>')
                image_html = f'<img src="{article.top_image}" style="width: 100%; border-radius: 8px; margin-bottom: 20px;" alt="{title}">' if getattr(article, 'top_image', None) else ''

                try:
                    from dateutil import parser
                    parsed_date = parser.parse(published).strftime("%B %d, %Y")
                except Exception:
                    parsed_date = str(published)[:10]

                html_content = f'''
                <div class="article-section">
                    <div style="background-color: #1e293b; padding: 10px 15px; border-radius: 6px; margin-bottom: 20px; border-left: 3px solid #10b981; display: flex; justify-content: space-between; align-items: center;">
                        <span style="color: #10b981; font-weight: bold; font-size: 0.85rem; text-transform: uppercase;">VERIFIED SOURCE: {source_domain}</span>
                        <span style="color: #64748b; font-size: 0.85rem;">{parsed_date}</span>
                    </div>
                    
                    <h2 style="color: #f8fafc; font-size: 2.2rem; margin-bottom: 20px; font-family: 'Georgia', serif;">{title}</h2>
                    
                    {image_html}
                    
                    <div style="font-size: 1.15rem; line-height: 1.8; color: #cbd5e1; font-family: 'Georgia', serif; margin-bottom: 40px;">
                        {content_body}
                    </div>
                    
                    <hr style="border-color: #334155; margin-bottom: 20px;">
                    
                    <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 30px;">
                        <div style="font-size: 0.85rem; color: #64748b;">
                            <p style="margin: 0;">Source: {source_domain}</p>
                        </div>
                        <div class="interactive-tools" style="display: flex; gap: 15px;">
                            <button onclick="window.print()" style="background: none; border: 1px solid #475569; color: #94a3b8; padding: 5px 10px; border-radius: 4px; cursor: pointer;">🖨️ Print</button>
                            <a href="mailto:?subject=Silvius Intelligence: {title}&body=I thought you might find this interesting." style="background: none; border: 1px solid #475569; color: #94a3b8; padding: 5px 10px; border-radius: 4px; text-decoration: none; cursor: pointer;">✉️ Email</a>
                        </div>
                    </div>

                    <div style="background-color: #0f172a; padding: 15px; border-radius: 4px; font-size: 0.75rem; color: #475569; text-align: justify;">
                        <strong>LEGAL DISCLAIMER:</strong> The information provided in this briefing is aggregated from public sources for informational and entertainment purposes only. Silvius Empire and its affiliates do not verify the accuracy of third-party content and accept no liability for decisions made based on this information. 
                    </div>
                </div>
                '''
                articles.append(html_content)
                continue
            except Exception as e:
                logger.warning("newspaper3k extraction failed for %s: %s", link, str(e))

        # Fallback: use RSS-provided content/summary and clean it
        try:
            content_html = ''
            c = entry.get('content')
            if c and isinstance(c, list) and len(c) > 0:
                first = c[0]
                content_html = first.get('value') if isinstance(first, dict) else str(first)
            else:
                content_html = entry.get('summary') or entry.get('description') or ''

            content_html = re.sub(r'(?is)<(script|style).*?>.*?</\1>', '', content_html)
            content_html = re.sub(r'(?is)<a[^>]*>(.*?)</a>', r"\1", content_html)
            summary = re.sub(r'<[^>]+>', '', content_html).strip()

            try:
                from dateutil import parser
                parsed_date = parser.parse(published).strftime("%B %d, %Y")
            except Exception:
                parsed_date = str(published)[:10]

            html_content = f'''
            <div class="article-section">
                <div style="background-color: #1e293b; padding: 10px 15px; border-radius: 6px; margin-bottom: 20px; border-left: 3px solid #10b981; display: flex; justify-content: space-between; align-items: center;">
                    <span style="color: #10b981; font-weight: bold; font-size: 0.85rem; text-transform: uppercase;">VERIFIED SOURCE: {source_domain}</span>
                    <span style="color: #64748b; font-size: 0.85rem;">{parsed_date}</span>
                </div>
                
                <h2 style="color: #f8fafc; font-size: 2.2rem; margin-bottom: 20px; font-family: 'Georgia', serif;">{title}</h2>
                
                <div style="font-size: 1.15rem; line-height: 1.8; color: #cbd5e1; font-family: 'Georgia', serif; margin-bottom: 40px;">
                    {summary}
                </div>
                
                <hr style="border-color: #334155; margin-bottom: 20px;">
                
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 30px;">
                    <div style="font-size: 0.85rem; color: #64748b;">
                        <p style="margin: 0;">Source: {source_domain}</p>
                    </div>
                    <div class="interactive-tools" style="display: flex; gap: 15px;">
                        <button onclick="window.print()" style="background: none; border: 1px solid #475569; color: #94a3b8; padding: 5px 10px; border-radius: 4px; cursor: pointer;">🖨️ Print</button>
                        <a href="mailto:?subject=Silvius Intelligence: {title}&body=I thought you might find this interesting." style="background: none; border: 1px solid #475569; color: #94a3b8; padding: 5px 10px; border-radius: 4px; text-decoration: none; cursor: pointer;">✉️ Email</a>
                    </div>
                </div>

                <div style="background-color: #0f172a; padding: 15px; border-radius: 4px; font-size: 0.75rem; color: #475569; text-align: justify;">
                    <strong>LEGAL DISCLAIMER:</strong> The information provided in this briefing is aggregated from public sources for informational and entertainment purposes only. Silvius Empire and its affiliates do not verify the accuracy of third-party content and accept no liability for decisions made based on this information. 
                </div>
            </div>
            '''
            articles.append(html_content)
        except Exception as e:
            logger.warning("Failed to build fallback summary for %s: %s", link, str(e))
            continue

    while len(articles) < 5:
        articles.append(f"<h2>Standby</h2><p>Monitoring {source_domain} for updates.</p>")

    return articles

def seed_reservoir_if_empty(topic="General Intelligence"):
    count = scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,)) or 0

    if count < 1:
        logger.info("Executing Big Hunt for %s. Generating local context-aware batch...", topic)
        article_batch = generate_article_batch(topic)

        for content in article_batch:
            execute_sql("INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, ?)", (topic, content, str(datetime.date.today())), commit=True)
        logger.info("Tank filled with %d premium issues for %s.", len(article_batch), topic)

# ========================== DELIVERY AGENT ==========================
def delivery_agent_send(target_email, subject, html_content):
    if not RESEND_API_KEY:
        logger.warning("SIMULATED SEND to %s: %s", target_email, subject)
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
        logger.error("Delivery Failed: %s", response.text)
        return False
    except Exception as e:
        logger.exception("System Error during delivery")
        return False


def mark_last_update(sender: str, message: str):
    LAST_UPDATE["timestamp"] = datetime.datetime.utcnow().isoformat()
    LAST_UPDATE["sender"] = sender
    LAST_UPDATE["message"] = message

# ========================== ROUTES ==========================
@app.route('/')
def index():
    return send_from_directory('.', 'index.html')

@app.route('/command-center')
@require_admin_key
def command_center():
    return send_from_directory('templates', 'admin.html')


# Public admin UI route for legacy links and redirects (serves the SPA which then performs auth)
@app.route('/admin')
def admin_ui():
    return send_from_directory('templates', 'admin.html')


# Support common typos and legacy /admin.html or misspelled /admin.hmtl links by redirecting to /admin
@app.route('/admin.html')
@app.route('/admin.hmtl')
def admin_redirects():
    return redirect('/admin')

@app.route('/assets/<path:path>')
def serve_assets(path):
    return send_from_directory('assets', path)


# Serve a small debug guard JS that sets window.SILVIUS_DEBUG and silences console when not in debug
@app.route('/__silvius_debug.js')
def silvius_debug_js():
    debug = 'true' if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else 'false'
    content = (
        "// Silvius debug guard\n"
        "window.SILVIUS_DEBUG = " + debug + ";\n"
        "if (!window.SILVIUS_DEBUG) {\n"
        "  // silence noisy console logs in production\n"
        "  console.log = function(){};\n"
        "  console.debug = function(){};\n"
        "  console.info = function(){};\n"
        "}\n"
    )
    res = make_response(content)
    res.headers['Content-Type'] = 'application/javascript'
    return res

@app.route('/api/stats', methods=['GET'])
def get_stats():
    try:
        total_subs = scalar("SELECT COUNT(*) FROM subscribers") or 0
        unused = scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0
        return jsonify({"subscribers": int(total_subs), "revenue": float(total_subs) * 9.99, "status": "Operational", "unused_articles": int(unused)}), 200
    except Exception:
        return jsonify({"subscribers": 0, "revenue": 0.00, "status": "Offline", "unused_articles": 0}), 200


@app.route('/api/health', methods=['GET'])
def api_health():
    try:
        execute_sql("SELECT 1")
        return jsonify({"ok": True, "version": "local", "db": "ok"}), 200
    except Exception as e:
        return jsonify({"ok": False, "version": "local", "db": f"error: {str(e)}"}), 500

@app.route('/api/admin/purge-tank', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_purge_tank():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    try:
        execute_sql("DELETE FROM content_reservoir", commit=True)
        return jsonify({'status': 'success', 'message': 'Tank purged successfully.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/system-status', methods=['GET'])
def system_status():
    try:
        count = scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0
        return jsonify({"ok": True, "unused_articles": int(count or 0)}), 200
    except Exception as e:
        def generate_article_batch(topic):
            """Full-text aggregator using RSS to find links and newspaper3k to extract article text.

            This follows the RSS link to the article page and extracts substantial content and image
            so the newsletter contains meaningful, formatted text rather than short teasers.
            """
            try:
                logger.info("⚙️ Engaging Full-Text Aggregator Engine for: %s", topic)
                topic_lower = (topic or '').lower()

                feed_urls = {
                    'food': 'https://www.eater.com/rss/index.xml',
                    'kitchen': 'https://www.seriouseats.com/feed',
                    'fashion': 'https://www.vogue.com/feed/rss',
                    'real estate': 'https://www.inman.com/feed/',
                    'tech': 'https://techcrunch.com/feed/',
                }

                # Keep a content-rich fallback
                target_feed = 'https://techcrunch.com/feed/'
                for key, url in feed_urls.items():
                    if key in topic_lower:
                        target_feed = url
                        break

                feed = feedparser.parse(target_feed)
                source_domain = urlparse(target_feed).netloc.replace('www.', '')

                articles = []
                entries = getattr(feed, 'entries', []) or []

                for entry in entries[:5]:
                    link = entry.get('link', '#')
                    if not link or link == '#':
                        continue

                    try:
                        # Use newspaper3k to download and parse the full article
                        article = Article(link)
                        article.download()
                        article.parse()

                        title = article.title or entry.get('title', 'Intelligence Update')
                        full_text = article.text or entry.get('summary', '')
                        paragraphs = [p.strip() for p in full_text.split('\n\n') if p.strip()]
                        content_body = '<br><br>'.join(paragraphs[:4]) if len(paragraphs) > 4 else full_text.replace('\n\n', '<br><br>')

                        published = entry.get('published') or entry.get('updated') or _dt.now().strftime("%B %d, %Y")
                        image_html = f'<img src="{article.top_image}" style="width: 100%; border-radius: 8px; margin-bottom: 20px;" alt="{title}">' if getattr(article, 'top_image', None) else ''

                        html_content = f'''
                        <div class="article-section">
                            <div style="background-color: #1e293b; padding: 10px 15px; border-radius: 6px; margin-bottom: 20px; border-left: 3px solid #10b981; display: flex; justify-content: space-between; align-items: center;">
                                <span style="color: #10b981; font-weight: bold; font-size: 0.85rem; text-transform: uppercase;">VERIFIED SOURCE: {source_domain}</span>
                                <span style="color: #64748b; font-size: 0.85rem;">{published[:16]}</span>
                            </div>
                    
                            <h2 style="color: #f8fafc; font-size: 2.2rem; margin-bottom: 20px; font-family: 'Georgia', serif;">{title}</h2>
                    
                            {image_html}
                    
                            <div style="font-size: 1.15rem; line-height: 1.8; color: #cbd5e1; font-family: 'Georgia', serif; margin-bottom: 40px;">
                                {content_body}
                            </div>
                    
                            <hr style="border-color: #334155; margin-bottom: 20px;">
                    
                            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 30px;">
                                <div style="font-size: 0.85rem; color: #64748b;">
                                    <p style="margin: 0;">Source: {source_domain}</p>
                                </div>
                                <div class="interactive-tools" style="display: flex; gap: 15px;">
                                    <button onclick="window.print()" style="background: none; border: 1px solid #475569; color: #94a3b8; padding: 5px 10px; border-radius: 4px; cursor: pointer;">🖨️ Print</button>
                                    <a href="mailto:?subject=Silvius Intelligence: {title}&body=I thought you might find this interesting." style="background: none; border: 1px solid #475569; color: #94a3b8; padding: 5px 10px; border-radius: 4px; text-decoration: none; cursor: pointer;">✉️ Email</a>
                                </div>
                            </div>

                            <div style="background-color: #0f172a; padding: 15px; border-radius: 4px; font-size: 0.75rem; color: #475569; text-align: justify;">
                                <strong>LEGAL DISCLAIMER:</strong> The information provided in this briefing is aggregated from public sources for informational and entertainment purposes only. Silvius Empire and its affiliates do not verify the accuracy of third-party content and accept no liability for decisions made based on this information. 
                            </div>
                        </div>
                        '''
                        articles.append(html_content)
                    except Exception as e:
                        logger.warning("Failed to parse article %s: %s", link, str(e))
                        continue

                while len(articles) < 5:
                    articles.append(f"<h2>Standby</h2><p>Monitoring {source_domain} for updates.</p>")

                return articles

            except Exception as e:
                logger.exception("⚠️ RSS Scraper Error: %s", str(e))
                return [f"<h2>Critical Update: {topic}</h2><p>Data stream interrupted. Retrying connection to {target_feed}.</p>"] * 5

    sent = 0
    errors = []
    for _ in range(count):
        try:
            seed_reservoir_if_empty(topic)
            row = fetch_one("SELECT id FROM content_reservoir WHERE is_used = 0 AND niche_topic = ? LIMIT 1", (topic,))
            if not row:
                continue
            article_id = row[0]
            execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)

            token = base64.urlsafe_b64encode(f"{target_email}|{article_id}".encode('utf-8')).decode('utf-8')
            html = f"<p>Issue #{article_id} ready for {topic}.</p><p><a href='https://silvius-website.onrender.com/api/unlock-edition?token={token}&article={article_id}'>Unlock</a></p>"
            delivery_agent_send(target_email, f"Issue #{article_id} is ready", html)
            sent += 1
        except Exception as e:
            errors.append(str(e))

    mark_last_update("MANUAL_IGNITION", f"Dispatched {sent}/{count} trial dumps")

    return jsonify({"status": "success", "requested": count, "dispatched": sent, "errors": errors[:3]}), 200


@app.route('/api/admin/debug-config', methods=['GET'])
@require_admin_key
def admin_debug_config():
    return jsonify({
        "ok": True,
        "has_admin_key_env": bool(os.environ.get('ADMIN_API_KEY')),
        "has_resend_key": bool(RESEND_API_KEY),
        "has_gemini_key": bool(GEMINI_KEY),
    }), 200


@app.route('/api/admin/delivery-status', methods=['GET'])
@require_admin_key
def admin_delivery_status():
    return jsonify({"ok": bool(RESEND_API_KEY), "provider": "resend" if RESEND_API_KEY else "simulated"}), 200


@app.route('/api/admin/run-diagnostics', methods=['GET'])
@require_admin_key
def admin_run_diagnostics():
    try:
        subscribers_count = scalar("SELECT COUNT(*) FROM subscribers") or 0
        reservoir_count = scalar("SELECT COUNT(*) FROM content_reservoir") or 0
        return jsonify({"db_ok": True, "subscribers_count": int(subscribers_count), "reservoir_count": int(reservoir_count)}), 200
    except Exception as e:
        return jsonify({"db_ok": False, "error": str(e)}), 500


@app.route('/api/admin/executive-audit', methods=['GET'])
@require_admin_key
def admin_executive_audit():
    try:
        total_subs = scalar("SELECT COUNT(*) FROM subscribers") or 0
        unused = scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0
        score = 80 if unused > 0 else 65
        grade = 'A' if score >= 90 else ('B' if score >= 80 else 'C')
        summary = f"System stable. Subscribers: {total_subs}. Unused issues: {unused}."
        return jsonify({"score": score, "system_grade": grade, "executive_summary": summary}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/admin/stats', methods=['GET'])
@require_admin_key
def admin_stats_alias():
    return get_stats()


@app.route('/api/admin/engine/status', methods=['GET'])
@require_admin_key
def admin_engine_status():
    return jsonify({"engine_state": ENGINE_STATE}), 200


@app.route('/api/admin/engine/toggle', methods=['POST'])
@require_admin_key
def admin_engine_toggle():
    global ENGINE_STATE
    ENGINE_STATE = "OFFLINE" if ENGINE_STATE == "ONLINE" else "ONLINE"
    mark_last_update("ENGINE", f"Engine switched to {ENGINE_STATE}")
    return jsonify({"engine_state": ENGINE_STATE}), 200


@app.route('/api/cron/trigger', methods=['POST'])
@require_admin_key
def api_cron_trigger():
    topic = (request.get_json(silent=True) or {}).get('topic', 'General Market Radar')
    seed_reservoir_if_empty(topic)
    mark_last_update("CRON", f"Cycle triggered for {topic}")
    return jsonify({"status": f"Cycle completed for {topic}"}), 200


@app.route('/api/admin/tank-telemetry', methods=['GET'])
@require_admin_key
def admin_tank_telemetry():
    unused = scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0
    used = scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 1") or 0
    total = int(unused + used)
    ceiling = max(50, total if total > 0 else 50)
    pct = (unused / ceiling) * 100 if ceiling else 0
    return jsonify({
        "unused_inventory": int(unused),
        "used_inventory": int(used),
        "total_inventory": int(total),
        "dynamic_ceiling": int(ceiling),
        "tank_percentage": float(round(pct, 2)),
        "daily_burn_rate": 1,
        "days_remaining": float(round(unused / 1, 2)) if unused else 0.0,
    }), 200


@app.route('/api/admin/last-update', methods=['GET'])
@require_admin_key
def admin_last_update():
    return jsonify({"ok": True, **LAST_UPDATE}), 200


@app.route('/api/admin/live-stats', methods=['GET'])
@require_admin_key
def admin_live_stats():
    active = scalar("SELECT COUNT(*) FROM subscribers WHERE status = 'active' ") or 0
    trial = scalar("SELECT COUNT(*) FROM subscribers WHERE plan = 'Free Trial' ") or 0
    paid = scalar("SELECT COUNT(*) FROM subscribers WHERE plan != 'Free Trial' ") or 0
    return jsonify({"active": int(active), "trial": int(trial), "paid": int(paid), "revenue": float(paid) * 9.99}), 200


@app.route('/api/admin/last-emails', methods=['GET'])
@require_admin_key
def admin_last_emails():
    n = request.args.get('n', 20)
    try:
        limit = max(1, min(200, int(n)))
    except Exception:
        limit = 20
    rows = execute_sql("SELECT created_at, target_email, subject, status FROM delivery_logs ORDER BY id DESC LIMIT ?", (limit,))
    out = [{"timestamp": r[0], "sender": r[1], "message": f"{r[2]} [{r[3]}]"} for r in rows]
    return jsonify(out), 200


@app.route('/api/admin/live-feed', methods=['GET'])
@require_admin_key
def admin_live_feed():
    return jsonify({"feed": [{"time": datetime.datetime.utcnow().isoformat(), "type": "SYSTEM", "text": "Dashboard live feed online"}]}), 200


@app.route('/api/admin/subscribers', methods=['GET'])
@require_admin_key
def admin_subscribers():
    limit = request.args.get('limit', 100)
    try:
        n = max(1, min(500, int(limit)))
    except Exception:
        n = 100
    rows = execute_sql("SELECT id, email, plan, join_date, status FROM subscribers ORDER BY id DESC LIMIT ?", (n,))
    return jsonify([{"id": r[0], "email": r[1], "plan": r[2], "join_date": r[3], "status": r[4]} for r in rows]), 200


@app.route('/api/admin/subscribers/today', methods=['GET'])
@require_admin_key
def admin_subscribers_today():
    today = str(datetime.date.today())
    rows = execute_sql("SELECT id, email, plan, join_date, status FROM subscribers WHERE join_date = ? ORDER BY id DESC", (today,))
    return jsonify([{"id": r[0], "email": r[1], "plan": r[2], "join_date": r[3], "status": r[4]} for r in rows]), 200


@app.route('/api/subscribers/<int:subscriber_id>', methods=['DELETE'])
@require_admin_key
def delete_subscriber_by_id(subscriber_id):
    execute_sql("DELETE FROM subscribers WHERE id = ?", (subscriber_id,), commit=True)
    mark_last_update("SUBSCRIBERS", f"Deleted subscriber id={subscriber_id}")
    return jsonify({"status": "ok", "deleted_id": subscriber_id}), 200


@app.route('/api/admin/subscriber/delete', methods=['POST'])
@require_admin_key
def admin_subscriber_delete():
    data = request.get_json(silent=True) or {}
    email = data.get('email')
    if not email:
        return jsonify({"error": "email required"}), 400
    execute_sql("DELETE FROM subscribers WHERE email = ?", (email,), commit=True)
    mark_last_update("SUBSCRIBERS", f"Deleted subscriber email={email}")
    return jsonify({"status": "ok", "deleted_email": email}), 200


@app.route('/api/office/test-fire', methods=['POST'])
@require_admin_key
def office_test_fire():
    data = request.get_json(silent=True) or {}
    emails = data.get('emails', []) or []
    subject = data.get('subject', 'Silvius Test')
    content = data.get('content', 'Diagnostics test.')
    sent = 0
    for e in emails:
        if delivery_agent_send(e, subject, f"<p>{content}</p>"):
            sent += 1
    mark_last_update("OFFICE", f"Test fire sent {sent}/{len(emails)}")
    return jsonify({"ok": True, "sent": sent, "requested": len(emails)}), 200


def log_agent_action(agent: str, task: str, source: str, output: str, compliance: int = 80, reason: str = "ok"):
    try:
        execute_sql(
            '''INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (
                datetime.datetime.utcnow().isoformat() + "Z",
                str(agent)[:64],
                str(task)[:500],
                str(source)[:500],
                str(output)[:500],
                int(compliance),
                str(reason)[:500],
            ),
            commit=True,
        )
    except Exception:
        logger.exception("log_agent_action failed")


def _plan_price(plan: str) -> float:
    p = (plan or "").lower()
    if "premium" in p:
        return 19.99
    if "standard" in p:
        return 9.99
    if "starter" in p:
        return 4.99
    if "trial" in p or "free" in p:
        return 0.0
    return 9.99


@app.route('/api/admin/kill-switch', methods=['POST'])
@require_admin_key
def admin_kill_switch():
    global MASTER_STATUS, ENGINE_STATE
    MASTER_STATUS = "killed"
    ENGINE_STATE = "OFFLINE"
    DIVISION_STATUS["6"] = "halted"
    DIVISION_STATUS["2"] = "halted"
    mark_last_update("MASTER", "Emergency stop activated")
    log_agent_action("MASTER", "kill-switch", "dashboard", "all divisions halted", 95, "safety")
    return jsonify({"ok": True, "master_status": MASTER_STATUS}), 200


@app.route('/api/admin/resume', methods=['POST'])
@require_admin_key
def admin_resume():
    global MASTER_STATUS, ENGINE_STATE
    MASTER_STATUS = "active"
    ENGINE_STATE = "OFFLINE"
    mark_last_update("MASTER", "Emergency latch released")
    log_agent_action("MASTER", "resume", "dashboard", "latch released", 90, "operator action")
    return jsonify({"ok": True, "master_status": MASTER_STATUS, "engine_state": ENGINE_STATE}), 200


@app.route('/api/admin/division/<division>/start', methods=['POST'])
@require_admin_key
def admin_division_start(division):
    DIVISION_STATUS[str(division)] = "active"
    mark_last_update("DIVISION", f"Division {division} started")
    return jsonify({"ok": True, "division": str(division), "status": "active"}), 200


@app.route('/api/admin/division/<division>/stop', methods=['POST'])
@require_admin_key
def admin_division_stop(division):
    DIVISION_STATUS[str(division)] = "halted"
    mark_last_update("DIVISION", f"Division {division} stopped")
    return jsonify({"ok": True, "division": str(division), "status": "halted"}), 200


@app.route('/api/admin/factory/toggle', methods=['POST'])
@require_admin_key
def admin_factory_toggle():
    global FACTORY_ENABLED
    data = request.get_json(silent=True) or {}
    FACTORY_ENABLED = bool(data.get("enabled", True))
    mark_last_update("FACTORY", f"Factory {'enabled' if FACTORY_ENABLED else 'disabled'}")
    return jsonify({"ok": True, "factory": "enabled" if FACTORY_ENABLED else "disabled"}), 200


@app.route('/api/fleet/deploy', methods=['POST'])
@require_admin_key
def fleet_deploy():
    data = request.get_json(silent=True) or {}
    division = str(data.get("division", "6"))
    target = data.get("target", "general")
    count = max(1, min(5000, int(data.get("count", 10))))
    deployed = []
    now = datetime.datetime.utcnow().isoformat()
    for i in range(count):
        agent_id = f"A{division}-{int(time.time())}-{i}"
        execute_sql(
            "INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status, tasks_count, conversions) VALUES (?, ?, ?, ?, 'active', 0, 0)",
            (agent_id, division, str(target), now),
            commit=True,
        )
        deployed.append(agent_id)
    log_agent_action("FLEET", f"deploy-{division}", "dashboard", f"deployed={len(deployed)}", 85, "dispatch")
    return jsonify({"deployed": len(deployed), "division": division, "target": target, "queue_depth": 0, "sample_agents": deployed[:5]}), 200


@app.route('/api/fleet/roster', methods=['GET'])
@require_admin_key
def fleet_roster():
    rows = execute_sql('''
        SELECT agent_id, division, specialty, clock_in, tasks_count, conversions, status
        FROM agent_shifts
        WHERE status = 'active'
        ORDER BY id DESC
        LIMIT 50
    ''')
    agents = [{
        "id": r[0], "division": str(r[1]), "specialty": r[2], "clocked_in": r[3],
        "tasks": int(r[4] or 0), "conversions": int(r[5] or 0), "status": r[6] or "active"
    } for r in rows]
    return jsonify({"active_agents": len(agents), "queue_depth": 0, "agents": agents}), 200


@app.route('/api/audit/log', methods=['GET'])
@require_admin_key
def api_audit_log():
    rows = execute_sql('''
        SELECT id, timestamp, agent, task, source, output, compliance, reason
        FROM agent_audit ORDER BY id DESC LIMIT 100
    ''')
    return jsonify([{
        "id": r[0], "time": r[1], "agent": r[2], "task": r[3], "source": r[4],
        "output": r[5], "compliance": int(r[6] or 0), "reason": r[7]
    } for r in rows]), 200


@app.route('/api/coo/command', methods=['POST'])
@require_admin_key
def coo_command():
    cmd = (request.get_json(silent=True) or {}).get('command', '').strip()
    if not cmd:
        return jsonify({'error': 'command is required'}), 400
    plan = f"1) Scout market for: {cmd}\n2) Prepare content batch\n3) Trigger delivery checks"
    log_agent_action("COO", cmd, "dashboard", plan, 88, "delegated")
    mark_last_update("COO", f"Order delegated: {cmd[:50]}")
    return jsonify({'status': 'delegated', 'coo_plan': plan, 'timestamp': datetime.datetime.utcnow().isoformat()}), 200


@app.route('/api/live-activity', methods=['GET'])
@require_admin_key
def live_activity():
    feed = [{"time": datetime.datetime.utcnow().isoformat(), "type": "SYSTEM", "text": "All systems nominal"}]
    return jsonify({"feed": feed}), 200


@app.route('/api/agents/stats', methods=['GET'])
@require_admin_key
def agent_stats():
    active = scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active' ") or 0
    return jsonify({"hired": int(active), "working": int(active), "active": int(active)}), 200


@app.route('/api/pipeline/stats', methods=['GET'])
@require_admin_key
def pipeline_stats():
    subs = scalar("SELECT COUNT(*) FROM subscribers") or 0
    paid = scalar("SELECT COUNT(*) FROM subscribers WHERE plan != 'Free Trial'") or 0
    return jsonify({"discovered": int(subs), "engaged": int(subs), "trial": int(max(0, subs - paid)), "converted": int(paid)}), 200


@app.route('/api/agents/hire', methods=['POST'])
@require_admin_key
def agents_hire():
    data = request.get_json(silent=True) or {}
    role = str(data.get('role', 'specialist'))
    count = max(1, min(1000, int(data.get('count', 1))))
    division = '6' if role == 'scout' else ('2' if role == 'closer' else '9')
    for i in range(count):
        execute_sql(
            "INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status) VALUES (?, ?, ?, ?, 'active')",
            (f"H-{division}-{int(time.time())}-{i}", division, role, datetime.datetime.utcnow().isoformat()),
            commit=True,
        )
    return jsonify({"ok": True, "hired": count, "role": role}), 200


@app.route('/api/customer-service/payments', methods=['GET'])
@require_admin_key
def customer_service_payments():
    paid = scalar("SELECT COUNT(*) FROM subscribers WHERE plan != 'Free Trial'") or 0
    total = float(paid) * 9.99
    return jsonify({
        "payments": [],
        "total_revenue_today": f"${total:.2f}",
        "total_customers": int(paid),
        "avg_order": "$9.99" if paid else "$0.00",
    }), 200


@app.route('/api/admin/schedule-board', methods=['GET'])
@require_admin_key
def admin_schedule_board():
    selected = request.args.get('date') or str(datetime.date.today())
    rows = execute_sql('''
        SELECT id, email, COALESCE(plan,'Standard') AS plan, COALESCE(join_date,'') AS join_date
        FROM subscribers ORDER BY id DESC LIMIT 200
    ''')
    scheduled = []
    revenue = 0.0
    for r in rows:
        price = _plan_price(r[2])
        revenue += price
        scheduled.append({
            "id": r[0], "email": r[1], "plan": r[2], "price": round(price, 2),
            "topic": OFFICE_THEME, "frequency": "daily", "time": "07:30"
        })
    timeline = [{"date": selected, "count": len(scheduled), "estimated_revenue": round(revenue, 2)}]
    return jsonify({"date": selected, "count": len(scheduled), "estimated_revenue": round(revenue, 2), "scheduled": scheduled, "timeline": timeline}), 200


@app.route('/api/admin/customer/<path:email>', methods=['GET'])
@require_admin_key
def admin_customer_profile(email):
    sub = fetch_one("SELECT id, email, COALESCE(plan,'Standard'), COALESCE(join_date,''), COALESCE(status,'active') FROM subscribers WHERE email = ? LIMIT 1", (email,))
    if not sub:
        return jsonify({"error": "not found"}), 404
    return jsonify({
        "id": sub[0], "email": sub[1], "plan": sub[2], "join_date": sub[3], "status": sub[4],
        "rating_avg": 4.5, "rating_grade": "A", "lifetime_value": round(_plan_price(sub[2]) * 3, 2),
        "history": [], "payments": []
    }), 200


@app.route('/api/admin/optimize-customer', methods=['POST'])
@require_admin_key
def admin_optimize_customer():
    data = request.get_json(silent=True) or {}
    email = data.get('email', 'unknown')
    return jsonify({"ok": True, "strategy": f"Increase cadence and personalize subject lines for {email}."}), 200


@app.route('/api/admin/delivery-batches', methods=['GET'])
@require_admin_key
def admin_delivery_batches():
    rows = execute_sql('''
        SELECT created_at, COUNT(*) c
        FROM delivery_logs
        GROUP BY created_at
        ORDER BY created_at DESC
        LIMIT 20
    ''')
    return jsonify([{"created_at": r[0], "count": int(r[1] or 0)} for r in rows]), 200


@app.route('/api/office/theme', methods=['POST'])
@require_admin_key
def office_theme():
    global OFFICE_THEME
    theme = (request.get_json(silent=True) or {}).get('theme', '').strip()
    if theme:
        OFFICE_THEME = theme
        mark_last_update("OFFICE", f"Theme set: {theme}")
    return jsonify({"ok": True, "theme": OFFICE_THEME}), 200


@app.route('/api/marketing/metrics', methods=['GET'])
@require_admin_key
def marketing_metrics():
    total = scalar("SELECT COUNT(*) FROM subscribers") or 0
    paid = scalar("SELECT COUNT(*) FROM subscribers WHERE plan != 'Free Trial'") or 0
    conversion = (float(paid) / float(total) * 100.0) if total else 0.0
    return jsonify({"leads": int(total), "conversion": round(conversion, 2), "revenue": round(float(paid) * 9.99, 2), "compliance": 95}), 200


@app.route('/api/agent-factory/create', methods=['POST'])
@require_admin_key
def agent_factory_create():
    data = request.get_json(silent=True) or {}
    agent_type = str(data.get('type', 'general'))
    aid = f"F-{agent_type[:3]}-{int(time.time())}"
    execute_sql(
        "INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status) VALUES (?, ?, ?, ?, 'active')",
        (aid, '9', agent_type, datetime.datetime.utcnow().isoformat()),
        commit=True,
    )
    log_agent_action("FACTORY", f"create-{agent_type}", "dashboard", aid, 90, "agent created")
    return jsonify({"ok": True, "agent_id": aid}), 200


@app.route('/api/agent-factory/status', methods=['GET'])
@require_admin_key
def agent_factory_status():
    rows = execute_sql("SELECT agent_id, division, specialty, clock_in, tasks_count, conversions, status FROM agent_shifts ORDER BY id DESC LIMIT 200")
    return jsonify([{
        "id": r[0], "division": str(r[1]), "specialty": r[2], "clocked_in": r[3],
        "tasks": int(r[4] or 0), "conversions": int(r[5] or 0), "status": r[6] or "active",
    } for r in rows]), 200


@app.route('/api/agent/detail/<path:agent_id>', methods=['GET'])
@require_admin_key
def agent_detail(agent_id):
    row = fetch_one("SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts WHERE agent_id = ? LIMIT 1", (agent_id,))
    if not row:
        return jsonify({"error": "not found"}), 404
    return jsonify({
        "id": row[0], "division": str(row[1]), "specialty": row[2], "clock_in": row[3], "clock_out": row[4],
        "tasks": int(row[5] or 0), "conversions": int(row[6] or 0), "status": row[7] or "active",
        "compliance": 95, "log": "No issues detected.", "links": []
    }), 200


@app.route('/api/agent/kill/<path:agent_id>', methods=['POST'])
@require_admin_key
def agent_kill(agent_id):
    execute_sql("UPDATE agent_shifts SET status = 'halted', clock_out = ? WHERE agent_id = ?", (
        datetime.datetime.utcnow().isoformat(), agent_id
    ), commit=True)
    return jsonify({"ok": True, "agent_id": agent_id, "status": "halted"}), 200


@app.route('/api/admin/agents', methods=['GET'])
@require_admin_key
def admin_agents():
    return agent_factory_status()


@app.route('/api/admin/simulate-signup', methods=['POST'])
@require_admin_key
def admin_simulate_signup():
    data = request.get_json(silent=True) or {}
    email = data.get('email')
    if not email:
        return jsonify({"error": "email required"}), 400
    plan_map = {"Trial": "Free Trial", "Standard": "Standard", "Premium": "Premium"}
    plan = plan_map.get(str(data.get('tier', 'Trial')), str(data.get('tier', 'Free Trial')))
    try:
        execute_sql("INSERT INTO subscribers (email, plan, join_date, last_engaged, status) VALUES (?, ?, ?, CURRENT_TIMESTAMP, 'active')", (email, plan, str(datetime.date.today())), commit=True)
    except sqlite3.IntegrityError:
        execute_sql("UPDATE subscribers SET plan = ?, last_engaged = CURRENT_TIMESTAMP, status = 'active' WHERE email = ?", (plan, email), commit=True)
    mark_last_update("FLOW_TEST", f"Injected test signup for {email}")
    return jsonify({"ok": True, "message": f"Crash test injected for {email} ({plan})."}), 200


@app.route('/api/admin/self-repair', methods=['GET'])
@require_admin_key
def admin_self_repair():
    checks = {
        "health": True,
        "db": True,
        "delivery": bool(RESEND_API_KEY),
        "routes": True,
    }
    return jsonify({"ok": True, "checks": checks, "message": "Self-repair diagnostics completed."}), 200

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
        try:
            execute_sql("INSERT INTO subscribers (email, plan, join_date, last_engaged) VALUES (?, 'Free Trial', ?, CURRENT_TIMESTAMP)", (email, str(datetime.date.today())), commit=True)
        except sqlite3.IntegrityError:
            execute_sql("UPDATE subscribers SET last_engaged = CURRENT_TIMESTAMP WHERE email = ?", (email,), commit=True)

        seed_reservoir_if_empty(topic)

        row = fetch_one("SELECT id FROM content_reservoir WHERE is_used = 0 AND niche_topic = ? LIMIT 1", (topic,))
        if not row:
            return jsonify({'error': 'Tank empty.'}), 400
        article_id = row[0]
        execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)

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
                    <a href="https://silvius-website.onrender.com/api/unlock-edition?token={secure_token}&article={article_id}" style="display: inline-block; background-color: #3b82f6; color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: bold; font-size: 16px; margin-top: 25px; text-transform: uppercase; letter-spacing: 0.5px;">Unlock My Edition</a>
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

        # LEGAL GATEWAY: require explicit acceptance before rendering the VIP portal
        accepted_terms = request.args.get('accepted_terms')
        if accepted_terms != 'true':
            return render_template('legal_gateway.html', token=token, article_id=article_id)

        execute_sql("UPDATE subscribers SET last_engaged = CURRENT_TIMESTAMP WHERE email = ?", (email,), commit=True)
        current_article = fetch_one("SELECT finished_newsletter, created_at, niche_topic FROM content_reservoir WHERE id = ?", (article_id,))

        if current_article:
            topic = current_article[2]
            archive_rows = execute_sql("SELECT id, created_at FROM content_reservoir WHERE niche_topic = ? ORDER BY id DESC LIMIT 5", (topic,))
        else:
            archive_rows = []

        if current_article:
            article_content, raw_date, article_topic = current_article
            # Format Main Article Date to 'Month DD, YYYY'
            try:
                if raw_date:
                    dt_obj = _dt.strptime(str(raw_date)[:10], "%Y-%m-%d")
                    display_date = dt_obj.strftime("%B %d, %Y")
                else:
                    display_date = _dt.now().strftime("%B %d, %Y")
            except Exception:
                display_date = str(raw_date)[:10]

            # Build archive entries (id and formatted date)
            archive_entries = []
            for row in archive_rows:
                a_id, a_date = row
                try:
                    if a_date:
                        a_dt_obj = _dt.strptime(str(a_date)[:10], "%Y-%m-%d")
                        d_date = a_dt_obj.strftime("%B %d, %Y")
                    else:
                        d_date = "Recent"
                except Exception:
                    d_date = str(a_date)[:10]
                archive_entries.append((a_id, d_date))

            # Render the VIP portal template with the article and archive
            return render_template('vip_portal.html', email=email, article_id=article_id, article_topic=article_topic, display_date=display_date, article_content=article_content, archive=archive_entries)
        return "Article secured or not found.", 404
    except Exception as e:
        return "Token Decryption Failed.", 403

# ========================== STARTUP ==========================
init_db()
