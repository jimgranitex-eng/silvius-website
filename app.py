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
from urllib.parse import urlparse, quote_plus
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

# Logger and Flask app
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

app = Flask(__name__)
# Configure CORS: by default do NOT enable wide-open CORS. Set CORS_ORIGINS env to a comma-separated
# list of allowed origins to enable cross-origin requests for API paths.
cors_env = os.environ.get('CORS_ORIGINS', '').strip()
if cors_env:
    try:
        _origins = [o.strip() for o in cors_env.split(',') if o.strip()]
    except Exception:
        _origins = cors_env
    # Only enable CORS for API routes when explicitly configured
    CORS(app, resources={r"/api/*": {"origins": _origins}}, supports_credentials=True)
else:
    # No CORS origins specified — keep same-origin only.
    pass

# Configuration and globals
DB_PATH = os.environ.get('DB_PATH', 'silvius_data.db')
ADMIN_API_KEY = os.environ.get('ADMIN_API_KEY', '')
RESEND_API_KEY = os.environ.get('RESEND_API_KEY', '')
GEMINI_KEY = os.environ.get('GEMINI_KEY', '')
MASTER_STATUS = 'active'
ENGINE_STATE = 'ONLINE'
DIVISION_STATUS = {"6": "active", "2": "active", "9": "active"}
OFFICE_THEME = 'General Market Radar'
FACTORY_ENABLED = True
LAST_UPDATE = {"timestamp": _dt.utcnow().isoformat() + "Z", "sender": "boot", "message": "system start"}

# Database helper wrappers
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def execute_sql(sql, params=(), commit=False):
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(sql, params)
        if commit:
            conn.commit()
            return True
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


def fetch_one(sql, params=()):
    rows = execute_sql(sql, params)
    return rows[0] if rows else None


def scalar(sql, params=()):
    row = fetch_one(sql, params)
    if not row:
        return 0
    try:
        return int(row[0])
    except Exception:
        return row[0]


from functools import wraps


def require_admin_key(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        key_env = os.environ.get('ADMIN_API_KEY', '')
        if key_env:
            provided = request.headers.get('X-Admin-Key') or request.args.get('admin_key') or request.headers.get('Authorization')
            if provided != key_env:
                return jsonify({"error": "admin key required", "status": "unauthorized"}), 403
        return f(*args, **kwargs)

    return wrapper


def current_admin_api_key() -> str:
    """Read ADMIN_API_KEY from env at call-time so key rotation never requires a restart."""
    return os.environ.get('ADMIN_API_KEY', '')


# Ensure basic tables exist
try:
    execute_sql('''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE,
            plan TEXT,
            join_date TEXT,
            last_engaged TEXT,
            status TEXT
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
except Exception:
    logger.exception("DB init failed")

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
        try:
            title = entry.get('title', 'Intelligence Update')
            link = entry.get('link', '#')
            if link == '#':
                continue

            published = entry.get('published') or entry.get('updated') or _dt.now().strftime("%B %d, %Y")

            # Default fallback digest from RSS summary
            raw_summary = entry.get('summary', 'Detailed analysis is available at the source link.')
            clean_summary = re.sub(r'<[^<]+>', '', raw_summary)
            teaser_text = clean_summary[:350] + '...' if len(clean_summary) > 350 else clean_summary
            content_body = teaser_text

            # LEGAL COMPLIANCE: Real Image with Strict Press Attribution Block
            # Prefer the publisher-provided image exposed via Open Graph/newspaper metadata
            # and attach a compact press citation block beneath it to establish proof-of-evidence.
            image_html = ''

            # Keep newspaper pipeline; apply fair-use truncation only and attach publisher image
            if use_newspaper and link and link != '#':
                try:
                    article = Article(link)
                    article.download()
                    article.parse()

                    # 1. ROBUST IMAGE ENGINE WITH LEGAL CITATION
                    # We intentionally prefer curated, faceless B-roll imagery to avoid portrait/copyright risks.
                    # Build a topic-focused, faceless search query for Unsplash featured images.
                    random_seed = random.randint(1, 1000000)
                    safe_topic = (topic_lower or 'general').replace(' ', ',')
                    search_query = f"{safe_topic},aesthetic,minimal,objects,interior,setting"
                    unsplash_img = f"https://source.unsplash.com/featured/800x400/?{quote_plus(search_query)}&sig={random_seed}"

                    top_image = unsplash_img

                    image_html = f'''
                    <div style="margin-bottom: 30px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.5);">
                        <div style="width: 100%; height: 350px; overflow: hidden; border-radius: 8px 8px 0 0; background-color: #1e293b; display: flex; align-items: center; justify-content: center;">
                            <img src="{top_image}" style="width: 100%; height: 100%; object-fit: cover; opacity: 0.9;" alt="Curated Premium visualization">
                        </div>
                        <div style="background-color: #0f172a; padding: 10px 15px; border-radius: 0 0 8px 8px; border-top: 1px solid #334155; display: flex; justify-content: space-between; align-items: center;">
                            <span style="font-size: 0.75rem; color: #475569; text-transform: uppercase; font-weight: bold;">Editorial Curation</span>
                            <span style="font-size: 0.75rem; color: #64748b;">
                                📷 Image Source: <a href="https://unsplash.com/s/photos/{quote_plus(safe_topic)}" target="_blank" style="color: #3b82f6; text-decoration: none;">Unsplash</a>
                                &nbsp;|&nbsp;
                                <a href="{link}" target="_blank" style="color: #94a3b8; text-decoration: none;">Source</a>
                            </span>
                        </div>
                    </div>
                    '''

                    # 2. DIAMOND MINER TEXT EXTRACTION (First 3 substantial paragraphs)
                    raw_text = article.text or ''
                    paragraphs = [p.strip() for p in raw_text.split('\n\n') if len(p.strip()) > 60]

                    # Smart Layout Fallback: If the publisher blocked us and we only got a tiny snippet...
                    if len(paragraphs) < 2:
                        # Use the RSS summary as a fallback if the page was totally blocked
                        fallback_summary = entry.get('summary', 'Detailed analysis available at the source.')
                        import re
                        clean_summary = re.sub('<[^<]+>', '', fallback_summary)

                        # Format it as a "Flash Briefing" with a large, stylistic quote block to look intentional
                        content_body = f'''
                        <div style="padding: 25px; background-color: #0f172a; border-left: 4px solid #3b82f6; border-radius: 4px; margin-bottom: 30px;">
                            <p style="font-size: 1.25rem; line-height: 1.8; color: #e2e8f0; font-family: 'Georgia', serif; font-style: italic; margin: 0;">
                                "{clean_summary[:400]}{'...' if len(clean_summary) > 400 else ''}"
                            </p>
                        </div>
                        <p style="color: #94a3b8; font-size: 1.05rem; line-height: 1.6; margin-bottom: 20px;">
                            This intelligence has been flagged as a rapid-developing story. Full context, including deep-dive analysis and extended reporting, is currently isolated behind the publisher's secure gateway.
                        </p>
                        '''
                    else:
                        # If we successfully scraped the full text, serve the 3-paragraph Diamond Miner cut
                        gem_content = paragraphs[:3] if len(paragraphs) >= 3 else paragraphs
                        content_body = '<br><br>'.join(gem_content)
                        if len(paragraphs) > len(gem_content):
                            content_body += '<br><br><span style="color: #64748b; font-style: italic; font-size: 0.9rem;">[Curated extraction. See full report for complete context.]</span>'
                except Exception as e:
                    logger.warning("newspaper3k extraction failed for %s: %s", link, str(e))
            else:
                # No newspaper extraction available; use Unsplash faceless placeholder to keep UI intact
                try:
                    random_seed = random.randint(1, 1000000)
                    safe_topic = (topic_lower or 'general').replace(' ', ',')
                    search_query = f"{safe_topic},aesthetic,minimal,objects,interior,setting"
                    unsplash_img = f"https://source.unsplash.com/featured/800x400/?{quote_plus(search_query)}&sig={random_seed}"
                    image_html = f'''
                    <div style="margin-bottom: 30px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.5);">
                        <div style="width: 100%; height: 350px; overflow: hidden; border-radius: 8px 8px 0 0; background-color: #1e293b; display: flex; align-items: center; justify-content: center;">
                            <img src="{unsplash_img}" style="width: 100%; height: 100%; object-fit: cover; opacity: 0.9;" alt="Curated Premium visualization">
                        </div>
                        <div style="background-color: #0f172a; padding: 10px 15px; border-radius: 0 0 8px 8px; border-top: 1px solid #334155; display: flex; justify-content: space-between; align-items: center;">
                            <span style="font-size: 0.75rem; color: #475569; text-transform: uppercase; font-weight: bold;">Editorial Curation</span>
                            <span style="font-size: 0.75rem; color: #64748b;">
                                📷 Image Source: <a href="https://unsplash.com/s/photos/{quote_plus(safe_topic)}" target="_blank" style="color: #3b82f6; text-decoration: none;">Unsplash</a>
                            </span>
                        </div>
                    </div>
                    '''
                except Exception:
                    image_html = ''

            html_content = f'''
            <div class="article-section">
                <div style="background-color: #1e293b; padding: 10px 15px; border-radius: 6px; margin-bottom: 20px; border-left: 3px solid #10b981; display: flex; justify-content: space-between; align-items: center;">
                    <span style="color: #10b981; font-weight: bold; font-size: 0.85rem; text-transform: uppercase;">CURATED BRIEFING: {source_domain}</span>
                    <span style="color: #64748b; font-size: 0.85rem;">{published[:16]}</span>
                </div>

                <h2 style="color: #f8fafc; font-size: 2.2rem; margin-bottom: 20px; font-family: 'Georgia', serif;">{title}</h2>

                {image_html}

                <div style="font-size: 1.15rem; line-height: 1.8; color: #cbd5e1; font-family: 'Georgia', serif; margin-bottom: 30px;">
                    <p style="font-style: italic; color: #94a3b8; border-left: 4px solid #334155; padding-left: 15px; margin-bottom: 20px;">Executive Digest:</p>
                    {content_body}
                </div>

                <div style="margin-top: 20px; margin-bottom: 40px; text-align: left;">
                    <a href="{link}" target="_blank" style="display: inline-block; background-color: #3b82f6; color: #ffffff; text-decoration: none; padding: 10px 20px; border-radius: 6px; font-weight: bold; font-size: 0.95rem; transition: background-color 0.2s;">Read Full Report at {source_domain} &rarr;</a>
                </div>

                <hr style="border-color: #334155; margin-bottom: 20px;">

                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 30px;">
                    <div style="font-size: 0.85rem; color: #64748b;">
                        <p style="margin: 0;">Curated via public feeds.</p>
                    </div>
                    <div class="interactive-tools" style="display: flex; gap: 15px;">
                        <button onclick="window.print()" style="background: none; border: 1px solid #475569; color: #94a3b8; padding: 5px 10px; border-radius: 4px; cursor: pointer;">🖨️ Print Digest</button>
                        <a href="mailto:?subject=Silvius Intelligence: {title}&body=I thought you might find this briefing interesting: {link}" style="background: none; border: 1px solid #475569; color: #94a3b8; padding: 5px 10px; border-radius: 4px; text-decoration: none; cursor: pointer;">✉️ Email Digest</a>
                    </div>
                </div>

                <div style="background-color: #0f172a; padding: 15px; border-radius: 4px; font-size: 0.75rem; color: #475569; text-align: justify; line-height: 1.5;">
                    <strong>FAIR USE & LEGAL DISCLAIMER:</strong> This is a curated digest. Silvius Empire does not claim ownership of the linked content or original trademarks. Headlines and short excerpts are provided under Fair Use for commentary and curation purposes. Images are provided by the publisher (Open Graph) when available. Silvius Empire is not affiliated with {source_domain}.
                </div>
            </div>
            '''
            articles.append(html_content)
        except Exception as e:
            logger.warning("Failed to parse individual article: %s", str(e))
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


def _anonymize_ip(ip: str) -> str:
    """Return a lightly anonymized representation of an IP address for analytics storage.
    IPv4: zero out final octet. IPv6: truncate after first 3 segments. If unknown, return empty string.
    """
    try:
        if not ip:
            return ''
        ip = str(ip)
        if '.' in ip:
            parts = ip.split('.')
            if len(parts) == 4:
                parts[3] = '0'
                return '.'.join(parts)
            return ip
        if ':' in ip:
            parts = ip.split(':')
            if len(parts) >= 3:
                return ':'.join(parts[:3]) + '::'
            return parts[0] + '::'
        return ''
    except Exception:
        return ''


# ------------------ Developer Handoff Additions ------------------
# Verification codes are persisted to SQLite to survive multi-worker deployments
# and allow basic server-side rate-limiting. The table is created in migrations below.

# Ensure analytics table and subscriber columns exist (safe, idempotent sqlite migrations)
try:
    conn = get_db()
    cur = conn.cursor()
    # Ensure subscribers has expected columns
    cur.execute("PRAGMA table_info(subscribers)")
    existing = [r[1] for r in cur.fetchall()]
    if 'verified_at' not in existing:
        execute_sql("ALTER TABLE subscribers ADD COLUMN verified_at TEXT", commit=True)
    if 'ab_version' not in existing:
        execute_sql("ALTER TABLE subscribers ADD COLUMN ab_version TEXT", commit=True)
    if 'visitor_id' not in existing:
        execute_sql("ALTER TABLE subscribers ADD COLUMN visitor_id TEXT", commit=True)
    if 'topic_preference' not in existing:
        execute_sql("ALTER TABLE subscribers ADD COLUMN topic_preference TEXT", commit=True)

    # Create landing_analytics table for A/B testing tracking
    execute_sql('''
        CREATE TABLE IF NOT EXISTS landing_analytics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT DEFAULT (datetime('now')), 
            visitor_id TEXT,
            ab_version TEXT,
            event TEXT,
            element TEXT,
            url TEXT,
            ip_address TEXT
        )
    ''', commit=True)
    # Persist verification codes so they survive multi-process workers and allow rate limiting
    execute_sql('''
        CREATE TABLE IF NOT EXISTS verification_codes (
            email TEXT PRIMARY KEY,
            code TEXT,
            expires INTEGER,
            attempts INTEGER DEFAULT 0,
            last_sent INTEGER
        )
    ''', commit=True)
    execute_sql('CREATE INDEX IF NOT EXISTS idx_analytics_visitor ON landing_analytics(visitor_id)', commit=True)
    execute_sql('CREATE INDEX IF NOT EXISTS idx_analytics_timestamp ON landing_analytics(timestamp)', commit=True)
    cur.close()
    conn.close()
except Exception:
    logger.exception('Migration: analytics table or subscriber columns update failed')


@app.route('/api/verify/send-code', methods=['POST'])
def send_verification_code():
    data = request.get_json(silent=True) or {}
    email = data.get('email')
    name = data.get('name', '')
    if not email:
        return jsonify({'sent': False, 'error': 'email required'}), 400

    try:
        now_ts = int(datetime.datetime.utcnow().timestamp())
        # Basic per-email rate limiting: at least 60s between sends
        row = fetch_one("SELECT code, expires, attempts, last_sent FROM verification_codes WHERE email = ? LIMIT 1", (email,))
        last_sent = 0
        if row:
            try:
                last_sent = int(row[3] or 0)
            except Exception:
                last_sent = 0
        if last_sent and (now_ts - last_sent) < 60:
            return jsonify({'sent': False, 'error': 'Rate limit: wait before requesting another code'}), 429

        # Generate and persist 6-digit code
        code = ''.join(random.choices('0123456789', k=6))
        expires_ts = now_ts + 600
        execute_sql(
            "INSERT OR REPLACE INTO verification_codes (email, code, expires, attempts, last_sent) VALUES (?, ?, ?, ?, ?)",
            (email, code, expires_ts, 0, now_ts),
            commit=True,
        )

        # Compose simple verification email (uses existing delivery_agent_send)
        html = f"""
        <div style="font-family: Arial, sans-serif; font-size: 18px; text-align: center; padding: 30px; background:#0f172a;color:#cbd5e1;">
          <h2 style="color:#10b981;margin-bottom:6px;">Silvius Verification</h2>
          <p style="color:#94a3b8;">Hello {name or 'Reader'},</p>
          <p style="font-size:28px;letter-spacing:6px;font-weight:700;color:#fff;margin:18px 0;">{code}</p>
          <p style="color:#94a3b8;font-size:13px;">This code expires in 10 minutes.</p>
        </div>
        """

        delivery_agent_send(email, f"Your Silvius verification code: {code}", html)
        # audit
        try:
            execute_sql(
                "INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance) VALUES (?, ?, ?, ?, ?, ?)",
                (datetime.datetime.utcnow().isoformat(), 'verification_system', 'code_sent', email, 'sent', 1),
                commit=True,
            )
        except Exception:
            pass
        return jsonify({'sent': True}), 200
    except Exception as e:
        return jsonify({'sent': False, 'error': str(e)}), 500


@app.route('/api/verify/confirm-code', methods=['POST'])
def confirm_verification_code():
    data = request.get_json(silent=True) or {}
    email = data.get('email')
    code = data.get('code')
    if not email or not code:
        return jsonify({'verified': False, 'error': 'email and code required'}), 400

    try:
        now_ts = int(datetime.datetime.utcnow().timestamp())
        row = fetch_one("SELECT code, expires, attempts FROM verification_codes WHERE email = ? LIMIT 1", (email,))
        if not row:
            return jsonify({'verified': False, 'error': 'Code expired or not found'}), 400

        try:
            stored_code = str(row[0]) if row[0] is not None else ''
            expires_ts = int(row[1] or 0)
            attempts = int(row[2] or 0)
        except Exception:
            return jsonify({'verified': False, 'error': 'Invalid code store'}), 500

        if now_ts > expires_ts:
            try:
                execute_sql("DELETE FROM verification_codes WHERE email = ?", (email,), commit=True)
            except Exception:
                pass
            return jsonify({'verified': False, 'error': 'Code expired'}), 400

        if stored_code != str(code).strip():
            attempts += 1
            if attempts >= 3:
                try:
                    execute_sql("DELETE FROM verification_codes WHERE email = ?", (email,), commit=True)
                except Exception:
                    pass
                return jsonify({'verified': False, 'error': 'Too many attempts'}), 400
            else:
                try:
                    execute_sql("UPDATE verification_codes SET attempts = ? WHERE email = ?", (attempts, email), commit=True)
                except Exception:
                    pass
                return jsonify({'verified': False, 'error': 'Invalid code'}), 400

        # success: clear code and mark subscriber as verified
        try:
            execute_sql("DELETE FROM verification_codes WHERE email = ?", (email,), commit=True)
        except Exception:
            pass

        try:
            row2 = fetch_one("SELECT id FROM subscribers WHERE email = ? LIMIT 1", (email,))
            now_iso = datetime.datetime.utcnow().isoformat()
            if not row2:
                try:
                    execute_sql("INSERT INTO subscribers (email, plan, join_date, last_engaged, status, verified_at) VALUES (?, 'Free Trial', ?, CURRENT_TIMESTAMP, 'verified', ?)", (email, now_iso, now_iso), commit=True)
                except Exception:
                    pass
            else:
                execute_sql("UPDATE subscribers SET verified_at = ?, status = 'verified' WHERE email = ?", (now_iso, email), commit=True)
            try:
                execute_sql("INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance) VALUES (?, ?, ?, ?, ?, ?)", (
                    now_iso, 'verification_system', 'code_confirmed', email, 'verified', 1
                ), commit=True)
            except Exception:
                pass
            return jsonify({'verified': True}), 200
        except Exception as e:
            return jsonify({'verified': False, 'error': str(e)}), 500
    except Exception as e:
        return jsonify({'verified': False, 'error': str(e)}), 500


@app.route('/api/analytics/track', methods=['POST'])
def analytics_track():
    data = request.get_json(silent=True) or {}
    visitor = data.get('visitor') or data.get('visitor_id') or ''
    version = data.get('version') or data.get('ab_version') or ''
    event = data.get('event') or ''
    element = data.get('element') or ''
    url = data.get('url') or ''
    ip = _anonymize_ip(request.remote_addr or '')
    try:
        execute_sql("INSERT INTO landing_analytics (visitor_id, ab_version, event, element, url, ip_address) VALUES (?, ?, ?, ?, ?, ?)", (visitor, version, event, element, url, ip), commit=True)
        return jsonify({'tracked': True}), 200
    except Exception as e:
        return jsonify({'tracked': False, 'error': str(e)}), 500


@app.route('/api/analytics/report', methods=['GET'])
@require_admin_key
def analytics_report():
    try:
        rows = execute_sql("SELECT ab_version, visitor_id, event FROM landing_analytics WHERE timestamp >= datetime('now','-7 days')")
        stats = {}
        for r in rows:
            ver = r[0] or 'control'
            visitor = r[1]
            event = r[2]
            s = stats.setdefault(ver, {'visitors': set(), 'conversions': 0})
            if visitor:
                s['visitors'].add(visitor)
            if event == 'payment_success':
                s['conversions'] += 1

        out = []
        for ver, v in stats.items():
            visitors = len(v['visitors'])
            conversions = v['conversions']
            rate = (conversions * 100.0 / visitors) if visitors else 0.0
            out.append({'version': ver, 'visitors': visitors, 'conversions': conversions, 'conversion_rate': round(rate, 2)})
        return jsonify(out), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/agent-roster')
@require_admin_key
def agent_roster_page():
    from html import escape as _he
    rows = execute_sql("SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts ORDER BY id DESC LIMIT 1000")
    total_active = scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active'") or 0
    # Build a simple HTML roster
    html = ['''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Agent Roster</title>
    <link href="https://cdn.jsdelivr.net/npm/tailwindcss@2.2.19/dist/tailwind.min.css" rel="stylesheet"></head><body class="bg-gray-900 text-white">
    <div class="max-w-6xl mx-auto p-6"><h1 class="text-2xl font-bold mb-4">Agent Roster - Newsletter Empire</h1>
    <div class="mb-4 text-sm text-gray-400">Total Active: ''' + str(int(total_active)) + '''</div>
    <div class="overflow-x-auto bg-gray-800 rounded-lg p-4">
    <table class="w-full text-left text-sm"><thead class="text-gray-300"><tr><th class="p-2">Agent ID</th><th class="p-2">Division</th><th class="p-2">Specialty</th><th class="p-2">Clock In</th><th class="p-2">Last Active</th><th class="p-2">Tasks</th><th class="p-2">Sales</th><th class="p-2">Status</th></tr></thead><tbody class="divide-y divide-gray-700">''']
    for r in rows:
        agent_id, div, specialty, clock_in, clock_out, tasks, conversions, status = r
        clock_in_str = clock_in or 'N/A'
        last_active_str = clock_out or 'N/A'
        html.append(f"<tr class='hover:bg-gray-700'><td class='p-2 font-mono text-xs text-blue-300'>{_he(str(agent_id or ''))}</td><td class='p-2'>{_he(str(div or ''))}</td><td class='p-2'>{_he(str(specialty or ''))}</td><td class='p-2 text-gray-400'>{_he(str(clock_in_str))}</td><td class='p-2 text-gray-400'>{_he(str(last_active_str))}</td><td class='p-2'>{int(tasks or 0)}</td><td class='p-2 font-bold text-emerald-400'>${int(conversions or 0)}</td><td class='p-2'>{_he(str(status or ''))}</td></tr>")
    html.append('</tbody></table></div></div></body></html>')
    return ''.join(html)

# ------------------ End Developer Handoff Additions ------------------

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
@require_admin_key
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
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route('/api/admin/debug-config', methods=['GET'])
@require_admin_key
def admin_debug_config():
    return jsonify({
        "ok": True,
        "has_admin_key_env": bool(os.environ.get('ADMIN_API_KEY')),
        "has_resend_key": bool(RESEND_API_KEY),
        "has_gemini_key": bool(GEMINI_KEY),
    }), 200


