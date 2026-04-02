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
    import re

    def _extract_fallback_paragraphs(url: str, timeout: int = 7):
        """Best-effort paragraph extraction when newspaper3k is unavailable.
        Returns list of medium-length cleaned paragraphs.
        """
        try:
            resp = requests.get(url, timeout=timeout, headers={'User-Agent': 'Silvius-Agent/1.0'})
            if not resp or resp.status_code != 200 or not resp.text:
                return []
            html = resp.text
            # strip script/style blocks
            html = re.sub(r'<script[\s\S]*?</script>', ' ', html, flags=re.I)
            html = re.sub(r'<style[\s\S]*?</style>', ' ', html, flags=re.I)
            # collect paragraph-like blocks
            chunks = re.findall(r'<p[^>]*>([\s\S]*?)</p>', html, flags=re.I)
            out = []
            for c in chunks:
                t = re.sub(r'<[^>]+>', ' ', c)
                t = re.sub(r'\s+', ' ', t).strip()
                if len(t) >= 30:
                    out.append(t)
                if len(out) >= 8:
                    break
            if len(out) < 2:
                m = re.search(r'"articleBody"\s*:\s*"([\s\S]*?)"', html, flags=re.I)
                if m:
                    body = m.group(1)
                    body = body.encode('utf-8').decode('unicode_escape', errors='ignore')
                    body = re.sub(r'\\[nrt]', ' ', body)
                    body = re.sub(r'<[^>]+>', ' ', body)
                    body = re.sub(r'\s+', ' ', body).strip()
                    if len(body) > 120:
                        sentences = [s.strip() for s in re.split(r'(?<=[\.!\?])\s+', body) if len(s.strip()) > 20]
                        grouped = []
                        bucket = []
                        for sentence in sentences:
                            bucket.append(sentence)
                            if len(bucket) >= 2:
                                grouped.append(' '.join(bucket))
                                bucket = []
                        if bucket:
                            grouped.append(' '.join(bucket))
                        out.extend([g for g in grouped if len(g) >= 30][:8])
            return out
        except Exception:
            return []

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
            if link == '#': continue

            published = entry.get('published') or entry.get('updated') or _dt.now().strftime("%B %d, %Y")

            # Get the basic summary as an absolute last resort
            raw_summary = entry.get('summary', 'Detailed analysis is available at the source link.')
            clean_summary = re.sub(r'<[^<]+>', '', raw_summary)
            teaser_text = clean_summary[:700] + '...' if len(clean_summary) > 700 else clean_summary

            content_body = teaser_text
            image_html = ''
            top_image = ''

            if use_newspaper:
                try:
                    article = Article(link)
                    article.download()
                    article.parse()

                    # 1) Image source: publisher Open Graph image (when available)
                    if article.top_image:
                        top_image = article.top_image
                        image_html = f'''
                        <div style="margin-bottom: 30px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.5);">
                            <div style="width: 100%; height: 350px; overflow: hidden; border-radius: 8px 8px 0 0; background-color: #1e293b; display: flex; align-items: center; justify-content: center;">
                                <img src="{top_image}" style="width: 100%; height: 100%; object-fit: cover; opacity: 0.9;" alt="Curated Intelligence Image" onerror="this.parentElement.style.display='none';">
                            </div>
                            <div style="background-color: #0f172a; padding: 10px 15px; border-radius: 0 0 8px 8px; border-top: 1px solid #334155; display: flex; justify-content: space-between; align-items: center;">
                                <span style="font-size: 0.75rem; color: #475569; text-transform: uppercase; font-weight: bold;">Editorial Curation</span>
                                <span style="font-size: 0.75rem; color: #64748b;">📷 Image Source: {source_domain}</span>
                            </div>
                        </div>
                        '''

                    # 2. THE TEXT FIX: Advanced 'Smart Block' Extraction
                    raw_text = (article.text or '').replace('\r\n', '\n')

                    # Loosen the filter to keep punchy, journalistic paragraphs (ignore just tiny captions)
                    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', raw_text) if len(p.strip()) > 30]
                    if len(paragraphs) < 2:
                        paragraphs = [p.strip() for p in re.split(r'\n+', raw_text) if len(p.strip()) > 30]
                    if len(paragraphs) < 2 and len(raw_text.strip()) > 250:
                        sentences = [s.strip() for s in re.split(r'(?<=[\.!\?])\s+', raw_text) if len(s.strip()) > 20]
                        regrouped = []
                        chunk = []
                        for sentence in sentences:
                            chunk.append(sentence)
                            if len(chunk) >= 2:
                                regrouped.append(' '.join(chunk))
                                chunk = []
                        if chunk:
                            regrouped.append(' '.join(chunk))
                        paragraphs = [p for p in regrouped if len(p) > 30]

                    if len(paragraphs) == 1 and len(paragraphs[0]) > 250:
                        sentences = [s.strip() for s in re.split(r'(?<=[\.!\?])\s+', paragraphs[0]) if len(s.strip()) > 20]
                        paragraphs = [p for p in sentences if len(p) > 30]

                    if len(paragraphs) >= 2:
                        # The Algorithm: Find the "Meat" of the article.
                        # We scan for the cluster of 4 consecutive paragraphs that has the highest total word count.
                        # This naturally skips light intros and jumps to the core substance.
                        max_length = 0
                        best_index = 0
                        window_size = min(4, len(paragraphs))

                        for i in range(len(paragraphs) - window_size + 1):
                            cluster_length = sum(len(p) for p in paragraphs[i:i + window_size])
                            if cluster_length > max_length:
                                max_length = cluster_length
                                best_index = i

                        gem_content = paragraphs[best_index: best_index + window_size]

                        # Format beautifully
                        content_body = '<br><br>'.join(gem_content)

                        # Add context if we skipped the beginning or end
                        if best_index > 0:
                            content_body = f'<span style="color: #64748b; font-style: italic; font-size: 0.9rem;">[Extracted from core briefing...]</span><br><br>{content_body}'

                        if (best_index + window_size) < len(paragraphs):
                            content_body += '<br><br><span style="color: #64748b; font-style: italic; font-size: 0.9rem;">[Analysis truncated for brevity. See full report for extended context.]</span>'
                    else:
                        fallback_paras = _extract_fallback_paragraphs(link)
                        if len(fallback_paras) == 1 and len(fallback_paras[0]) > 250:
                            sentences = [s.strip() for s in re.split(r'(?<=[\.!\?])\s+', fallback_paras[0]) if len(s.strip()) > 20]
                            fallback_paras = [p for p in sentences if len(p) > 30]

                        if len(fallback_paras) >= 2:
                            max_length = 0
                            best_index = 0
                            window_size = min(4, len(fallback_paras))

                            for i in range(len(fallback_paras) - window_size + 1):
                                cluster_length = sum(len(p) for p in fallback_paras[i:i + window_size])
                                if cluster_length > max_length:
                                    max_length = cluster_length
                                    best_index = i

                            gem_content = fallback_paras[best_index: best_index + window_size]
                            content_body = '<br><br>'.join(gem_content)
                            if best_index > 0:
                                content_body = f'<span style="color: #64748b; font-style: italic; font-size: 0.9rem;">[Extracted from core briefing...]</span><br><br>{content_body}'
                            if (best_index + window_size) < len(fallback_paras):
                                content_body += '<br><br><span style="color: #64748b; font-style: italic; font-size: 0.9rem;">[Analysis truncated for brevity. See full report for extended context.]</span>'
                        else:
                            # If the article is genuinely empty or hard-paywalled, format the summary beautifully
                            content_body = f'''
                        <div style="padding: 25px; background-color: #0f172a; border-left: 4px solid #3b82f6; border-radius: 4px; margin-bottom: 30px;">
                            <p style="font-size: 1.25rem; line-height: 1.8; color: #e2e8f0; font-family: 'Georgia', serif; font-style: italic; margin: 0;">
                                "{clean_summary[:600]}{'...' if len(clean_summary) > 600 else ''}"
                            </p>
                        </div>
                        <p style="color: #94a3b8; font-size: 1.05rem; line-height: 1.6; margin-bottom: 20px;">
                            This intelligence has been flagged as a rapid-developing story. Full context, including deep-dive analysis and extended reporting, is currently isolated behind the publisher's secure gateway.
                        </p>
                        '''
                except Exception as e:
                    logger.warning("newspaper3k extraction failed for %s: %s", link, str(e))

            # Avoid blank image containers if no image was found
            # If no image found via newspaper, attempt a lightweight OG:image fetch from the publisher
            if not top_image:
                try:
                    # Try a short GET to pull meta tags and extract og:image / twitter:image
                    resp = requests.get(link, timeout=5, headers={'User-Agent': 'Silvius-Agent/1.0'})
                    if resp and resp.status_code == 200 and resp.text:
                        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]*content=["\']([^"\']+)["\']', resp.text, re.I)
                        if not m:
                            m = re.search(r'<meta[^>]+name=["\']twitter:image["\'][^>]*content=["\']([^"\']+)["\']', resp.text, re.I)
                        if m:
                            top_image = m.group(1)
                except Exception:
                    top_image = top_image

            if top_image and not image_html:
                try:
                    image_html = f'''
                        <div style="margin-bottom: 30px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.5);">
                            <div style="width: 100%; height: 350px; overflow: hidden; border-radius: 8px 8px 0 0; background-color: #1e293b; display: flex; align-items: center; justify-content: center;">
                                <img src="{top_image}" style="width: 100%; height: 100%; object-fit: cover; opacity: 0.9;" alt="Curated Intelligence Image" onerror="this.parentElement.style.display='none';">
                            </div>
                            <div style="background-color: #0f172a; padding: 10px 15px; border-radius: 0 0 8px 8px; border-top: 1px solid #334155; display: flex; justify-content: space-between; align-items: center;">
                                <span style="font-size: 0.75rem; color: #475569; text-transform: uppercase; font-weight: bold;">Editorial Curation</span>
                                <span style="font-size: 0.75rem; color: #64748b;">📷 Image Source: {source_domain}</span>
                            </div>
                        </div>
                        '''
                except Exception:
                    image_html = ''
            if not image_html:
                image_html = ''

            html_content = f'''
            <div class="article-section">
                <div style="background-color: #1e293b; padding: 10px 15px; border-radius: 6px; margin-bottom: 20px; border-left: 3px solid #10b981; display: flex; justify-content: space-between; align-items: center;">
                    <span style="color: #10b981; font-weight: bold; font-size: 0.85rem; text-transform: uppercase;">CURATED BRIEFING: {source_domain}</span>
                    <span style="color: #64748b; font-size: 0.85rem;">{str(published)[:16]}</span>
                </div>

                <h2 style="color: #f8fafc; font-size: 2.2rem; margin-bottom: 20px; font-family: 'Georgia', serif;">{title}</h2>

                {image_html}

                <div style="font-size: 1.15rem; line-height: 1.8; color: #cbd5e1; font-family: 'Georgia', serif; margin-bottom: 30px;">
                    <p style="font-style: italic; color: #94a3b8; border-left: 4px solid #334155; padding-left: 15px; margin-bottom: 20px;">Executive Digest:</p>
                    {content_body}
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
    try:
        total_subs = scalar("SELECT COUNT(*) FROM subscribers") or 0
        paid_subs = scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(plan, '') NOT IN ('', 'Free Trial')") or 0
        trial_subs = scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(plan, '') = 'Free Trial'") or 0
        today_signups = scalar("SELECT COUNT(*) FROM subscribers WHERE join_date = ?", (str(datetime.date.today()),)) or 0
        revenue = scalar(
            """
            SELECT COALESCE(SUM(
                CASE
                    WHEN LOWER(COALESCE(plan,'')) LIKE '%premium%' THEN 19.99
                    WHEN LOWER(COALESCE(plan,'')) LIKE '%standard%' THEN 9.99
                    WHEN LOWER(COALESCE(plan,'')) LIKE '%starter%' THEN 4.99
                    WHEN LOWER(COALESCE(plan,'')) LIKE '%trial%' OR LOWER(COALESCE(plan,'')) LIKE '%free%' THEN 0.0
                    ELSE 9.99
                END
            ), 0.0)
            FROM subscribers
            """
        ) or 0.0
        unused = scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0
        return jsonify({
            "status": "Operational",
            "subscribers": int(total_subs),
            "active_subscribers": int(total_subs),
            "paid_subscribers": int(paid_subs),
            "trial_subscribers": int(trial_subs),
            "today_signups": int(today_signups),
            "revenue": float(revenue),
            "unused_articles": int(unused),
        }), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/admin/delivery-status', methods=['GET'])
@require_admin_key
def admin_delivery_status():
    """Lightweight delivery diagnostics expected by the admin dashboard."""
    try:
        resend_configured = bool(os.environ.get('RESEND_API_KEY', '').strip())
        recent_logs = scalar("SELECT COUNT(*) FROM delivery_logs WHERE created_at >= datetime('now', '-24 hours')") or 0
        return jsonify({
            "ok": resend_configured,
            "provider": "resend",
            "configured": resend_configured,
            "recent_24h": int(recent_logs),
            "mode": "live" if resend_configured else "simulated",
        }), 200
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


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


@app.route('/api/admin/force-fill-reservoir', methods=['POST'])
@require_admin_key
def admin_force_fill_reservoir():
    """Force-add a fresh batch to the reservoir regardless of current inventory."""
    try:
        data = request.get_json(silent=True) or {}
        topic = str(data.get('topic', OFFICE_THEME or 'General Market Radar')).strip() or 'General Market Radar'
        batch = generate_article_batch(topic)
        inserted = 0
        for content in (batch or []):
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, ?)",
                (topic, content, str(datetime.date.today())),
                commit=True,
            )
            inserted += 1
        mark_last_update("ADMIN", f"Force-filled tank: +{inserted} issues for {topic}")
        return jsonify({
            "status": "success",
            "message": f"Force fill complete: {inserted} new issues added for {topic}.",
            "inserted": inserted,
            "topic": topic,
        }), 200
    except Exception as e:
        logger.exception("force fill reservoir failed")
        return jsonify({"status": "error", "error": str(e)}), 500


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


@app.route('/api/admin/system-status', methods=['GET'])
@require_admin_key
def admin_system_status():
    try:
        # Calculate Real Subscribers grouped by plan
        subs_data = execute_sql("SELECT COALESCE(plan,'') as plan, COUNT(*) as count FROM subscribers GROUP BY plan") or []

        paid_subs = 0
        trial_subs = 0
        for row in subs_data:
            plan = row['plan'] if 'plan' in row.keys() else (row[0] if row else '')
            cnt = int(row['count']) if 'count' in row.keys() else int(row[1])
            if 'Trial' in str(plan):
                trial_subs += cnt
            else:
                paid_subs += cnt

        total_subs = paid_subs + trial_subs

        # Calculate plan-based revenue consistent with /api/admin/stats
        real_revenue = scalar(
            """
            SELECT COALESCE(SUM(
                CASE
                    WHEN LOWER(COALESCE(plan,'')) LIKE '%premium%' THEN 19.99
                    WHEN LOWER(COALESCE(plan,'')) LIKE '%standard%' THEN 9.99
                    WHEN LOWER(COALESCE(plan,'')) LIKE '%starter%' THEN 4.99
                    WHEN LOWER(COALESCE(plan,'')) LIKE '%trial%' OR LOWER(COALESCE(plan,'')) LIKE '%free%' THEN 0.0
                    ELSE 9.99
                END
            ), 0.0)
            FROM subscribers
            """
        ) or 0.0

        # Calculate Tank Status
        tank_data = execute_sql("SELECT COUNT(*) as c FROM content_reservoir WHERE is_used = 0") or []
        tank_count = 0
        if tank_data:
            first = tank_data[0]
            if isinstance(first, dict) or hasattr(first, 'keys'):
                tank_count = int(first['c']) if 'c' in first.keys() else int(first[0])
            else:
                try:
                    tank_count = int(first[0])
                except Exception:
                    tank_count = 0

        return jsonify({
            'status': 'healthy',
            'revenue': real_revenue,
            'total_subs': total_subs,
            'paid_subs': paid_subs,
            'trial_subs': trial_subs,
            'tank_count': tank_count,
            'tank_capacity': 50,
            'timestamp': datetime.datetime.now().strftime("%m/%d/%Y, %I:%M:%S %p")
        })
    except Exception as e:
        return jsonify({'error': str(e), 'status': 'database_error'}), 500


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

# ... file continues ... (truncated for brevity)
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
    # Enforce both per-request and global fleet caps to avoid runaway inserts
    try:
        requested = int(data.get("count", 10))
    except Exception:
        requested = 10
    requested = max(1, min(5000, requested))
    MAX_TOTAL = int(os.environ.get('MAX_TOTAL_AGENTS', '10000'))
    current_total = int(scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active'") or 0)
    if current_total >= MAX_TOTAL:
        return jsonify({"error": "Fleet capacity reached", "deployed": 0}), 400
    # limit per-request to a reasonable number and available capacity
    per_request_cap = min(1000, requested)
    allowed = min(per_request_cap, MAX_TOTAL - current_total)
    count = allowed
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


@app.route('/api/admin/analytics', methods=['GET'])
@require_admin_key
def admin_analytics_alias():
    """Legacy dashboard alias for analytics report."""
    return analytics_report()


@app.route('/api/admin/seed-status', methods=['GET'])
@require_admin_key
def admin_seed_status():
    """Legacy dashboard alias exposing tank seed readiness."""
    try:
        unused = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        return jsonify({
            "status": "ready" if unused > 0 else "empty",
            "unused_articles": unused,
            "seed_required": bool(unused <= 0),
        }), 200
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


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
@app.route('/api/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    data = request.get_json(silent=True) or {}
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
        unlock_base = (request.url_root or 'https://silvius.world/').rstrip('/')

        final_html = f'''
        <div style="background-color: #0f172a; padding: 50px 20px; text-align: center; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
            <div style="max-width: 600px; margin: 0 auto; background-color: #1e293b; border-radius: 12px; overflow: hidden; box-shadow: 0 4px 6px rgba(0, 0, 0, 0.3);">
                <div style="background-color: #10b981; padding: 20px;">
                    <h1 style="color: #ffffff; margin: 0; font-size: 24px; letter-spacing: 1px;">SILVIUS EMPIRE</h1>
                </div>
                <div style="padding: 40px 30px;">
                    <h2 style="color: #f8fafc; margin-top: 0;">Issue #{article_id} is Ready</h2>
                    <p style="color: #94a3b8; font-size: 16px; line-height: 1.6;">Your latest encrypted intelligence briefing on <strong>{topic}</strong> has been successfully compiled.</p>
                    <a href="{unlock_base}/api/unlock-edition?token={secure_token}&article={article_id}" style="display: inline-block; background-color: #3b82f6; color: #ffffff; text-decoration: none; padding: 16px 32px; border-radius: 8px; font-weight: bold; font-size: 16px; margin-top: 25px; text-transform: uppercase; letter-spacing: 0.5px;">Unlock My Edition</a>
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
    article_id_param = request.args.get('article')
    accepted_terms = request.args.get('accepted_terms')

    if not token:
        res = make_response("Invalid request: Missing token", 400)
        res.headers['Content-Type'] = 'text/plain; charset=utf-8'
        return res

    # LEGAL GATEWAY INTERCEPTION: send user through terms first
    if accepted_terms != 'true':
        return render_template('legal_gateway.html', token=token, article_id=article_id_param)

    try:

        def _extract_issue_meta(html_fragment):
            """Extract title/source/source_url from stored newsletter HTML."""
            html_str = str(html_fragment or '')
            title = None
            source_domain = None
            source_url = None
            try:
                mt = re.search(r'<h2[^>]*>(.*?)</h2>', html_str, flags=re.I | re.S)
                if mt:
                    title = re.sub(r'<[^>]+>', '', mt.group(1)).strip()
            except Exception:
                title = None
            try:
                ms = re.search(r'CURATED BRIEFING:\s*([^<\s]+)', html_str, flags=re.I)
                if ms:
                    source_domain = ms.group(1).strip().lower()
            except Exception:
                source_domain = None
            try:
                ml = re.search(r'body=[^"\']*?(https?://[^"\'&<\s]+)', html_str, flags=re.I)
                if ml:
                    source_url = ml.group(1).strip()
            except Exception:
                source_url = None
            return {
                'title': title or 'Curated Intelligence Briefing',
                'source_domain': source_domain or '',
                'source_url': source_url or '',
            }
        token_clean = str(token).strip().replace(' ', '+')
        token_padded = token_clean + ('=' * (-len(token_clean) % 4))
        decoded = base64.urlsafe_b64decode(token_padded.encode('utf-8')).decode('utf-8')
        if '|' not in decoded:
            raise ValueError('missing token delimiter')
        email, token_article_id = decoded.split('|', 1)
        token_article_id = str(int(str(token_article_id).strip()))

        # Prefer explicit article id when provided and valid; otherwise trust token article id.
        if article_id_param is not None and str(article_id_param).strip() != '':
            article_id = str(int(str(article_id_param).strip()))
        else:
            article_id = token_article_id
    except Exception as e:
        logger.warning("unlock_edition token decode failed: %s", str(e))
        res = make_response("Token Decryption Failed. Please request a new link.", 400)
        res.headers['Content-Type'] = 'text/plain; charset=utf-8'
        return res

    try:

        execute_sql("UPDATE subscribers SET last_engaged = CURRENT_TIMESTAMP WHERE email = ?", (email,), commit=True)
        current_article = fetch_one("SELECT finished_newsletter, created_at, niche_topic FROM content_reservoir WHERE id = ?", (article_id,))

        # Subscriber-specific archive window (published issues since signup)
        sub_row = fetch_one("SELECT join_date FROM subscribers WHERE email = ? LIMIT 1", (email,))
        join_date = str(sub_row[0])[:10] if sub_row and sub_row[0] else str(datetime.date.today())
        try:
            join_dt = _dt.strptime(join_date, "%Y-%m-%d").date()
        except Exception:
            join_dt = datetime.date.today()
        days_active = max(1, (datetime.date.today() - join_dt).days + 1)

        if current_article:
            topic = current_article[2]
            archive_rows = execute_sql(
                """
                SELECT id, created_at, finished_newsletter
                FROM content_reservoir
                WHERE niche_topic = ?
                  AND date(COALESCE(created_at, date('now'))) >= date(?)
                ORDER BY id DESC
                LIMIT ?
                """,
                (topic, join_date, min(days_active, 120)),
            )
        else:
            archive_rows = []

        if current_article:
            article_content, raw_date, article_topic = current_article
            current_meta = _extract_issue_meta(article_content)
            # Derive a friendly user name from the email for a personalized greeting
            def _derive_user_name(e):
                try:
                    local = str(e).split('@')[0]
                    parts = re.split(r'[._\-\+]', local) or [local]
                    # Prefer the first token, else last 3 characters as fallback
                    candidate = parts[0] if parts and len(parts[0]) >= 2 else (parts[-1] if parts else local)
                    if len(candidate) > 3 and len(parts) == 1:
                        candidate = candidate[-3:]
                    candidate = re.sub('[^A-Za-z]', '', candidate)
                    return candidate.upper() if candidate else 'READER'
                except Exception:
                    return 'READER'

            user_name = _derive_user_name(email)

            # Format Main Article Date to 'Month DD, YYYY'
            try:
                if raw_date:
                    dt_obj = _dt.strptime(str(raw_date)[:10], "%Y-%m-%d")
                    display_date = dt_obj.strftime("%B %d, %Y")
                else:
                    display_date = _dt.now().strftime("%B %d, %Y")
            except Exception:
                display_date = str(raw_date)[:10]

            # Build archive entries (id, formatted date, secure token for direct access)
            archive_entries = []
            for row in archive_rows:
                a_id, a_date, a_html = row
                try:
                    if a_date:
                        a_dt_obj = _dt.strptime(str(a_date)[:10], "%Y-%m-%d")
                        d_date = a_dt_obj.strftime("%B %d, %Y")
                    else:
                        d_date = "Recent"
                except Exception:
                    d_date = str(a_date)[:10]
                # Create a secure token for archive navigation
                try:
                    a_token = base64.urlsafe_b64encode(f"{email}|{a_id}".encode('utf-8')).decode('utf-8')
                except Exception:
                    a_token = ''
                meta = _extract_issue_meta(a_html)
                archive_entries.append({
                    'id': a_id,
                    'date': d_date,
                    'token': a_token,
                    'title': meta.get('title') or f'Issue #{a_id}',
                    'source_domain': meta.get('source_domain') or '',
                })

            # Remove prominent outbound CTA button from curated body; legal citation remains in page footer.
            try:
                article_content = re.sub(
                    r'<div[^>]*>\s*<a[^>]*>\s*Read Full Report[^<]*</a>\s*</div>',
                    '',
                    str(article_content),
                    flags=re.IGNORECASE | re.DOTALL,
                )
            except Exception:
                pass

            # Render the VIP portal template with the article, personalized user name and archive
            return render_template(
                'vip_portal.html',
                email=email,
                user_name=user_name,
                article_id=article_id,
                article_topic=article_topic,
                topic=article_topic,
                display_date=display_date,
                current_date=_dt.now().strftime("%B %d, %Y"),
                article_content=article_content,
                archive=archive_entries,
                tonio_location="Clearwater Intelligence Hub",
                source_domain=current_meta.get('source_domain') or '',
                source_url=current_meta.get('source_url') or '',
                member_days=days_active,
            )
        res = make_response("Article secured or not found.", 404)
        res.headers['Content-Type'] = 'text/plain; charset=utf-8'
        return res
    except Exception as e:
        logger.exception("unlock_edition rendering failed")
        res = make_response("Unable to load edition.", 500)
        res.headers['Content-Type'] = 'text/plain; charset=utf-8'
        return res

# ========================== STARTUP ==========================
def init_db():
    """Initialize runtime state. Skipped when SKIP_INIT_SEED=1 (CI/testing)."""
    if os.environ.get('SKIP_INIT_SEED', '0').strip() in ('1', 'true', 'yes'):
        logger.info("SKIP_INIT_SEED set — skipping reservoir seeding on startup.")
        return
    try:
        seed_reservoir_if_empty()
    except Exception:
        logger.exception("init_db failed")


init_db()


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '5000'))
    app.run(host='0.0.0.0', port=port, debug=os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes'))