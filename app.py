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
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session
from flask_cors import CORS
import logging
from contextlib import contextmanager
import functools

# Configure logging
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')

# Logger and Flask app
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

app = Flask(__name__)
# Session secret for admin login cookie (use a real secret in production)
app.secret_key = os.environ.get('ADMIN_COOKIE_SECRET') or os.environ.get('APP_SECRET') or 'dev-silvius-secret'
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

# Configuration and runtime defaults
DB_PATH = os.environ.get('DB_PATH', 'silvius_data.db')
MASTER_STATUS = 'active'
ENGINE_STATE = 'ONLINE'
DIVISION_STATUS = {"6": "active", "2": "active", "9": "active"}
OFFICE_THEME = 'General Market Radar'
FACTORY_ENABLED = True
LAST_UPDATE = {
    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
    "sender": "boot",
    "message": "system start",
}

# Lightweight admin decorator.
# Fail closed when the admin key is missing, and allow access only when a
# matching `X-Admin-Key`, `?admin_key=`, or `?key=` value is provided.
def require_admin_key(f):
    @functools.wraps(f)
    def _wrapped(*args, **kwargs):
        try:
            if request.method == 'OPTIONS':
                return make_response('', 200)
        except Exception:
            pass

        # Allow session-based admin authentication (set via /api/admin/login)
        try:
            if session.get('admin'):
                return f(*args, **kwargs)
        except Exception:
            pass

        admin_key = current_admin_api_key()
        if not admin_key:
            return jsonify({'error': 'ADMIN_API_KEY not configured'}), 503

        provided = ''
        try:
            provided = (
                request.headers.get('X-Admin-Key')
                or request.args.get('admin_key')
                or request.args.get('key')
                or ''
            ).strip()
        except Exception:
            provided = ''

        # Header/query param check
        if provided and provided == admin_key:
            return f(*args, **kwargs)

        # Finally, allow session cookie if present
        try:
            if session.get('admin'):
                return f(*args, **kwargs)
        except Exception:
            pass

        return jsonify({'error': 'admin auth required'}), 401
    return _wrapped


def current_admin_api_key() -> str:
    """Read ADMIN_API_KEY from env at call-time so key rotation never requires a restart."""
    return (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY') or '').strip()


def current_resend_api_key() -> str:
    """Read RESEND_API_KEY from env at call-time so key changes do not require a restart."""
    return (os.environ.get('RESEND_API_KEY') or '').strip()


# --- Lightweight DB helpers (minimal, file-backed SQLite) ---
_DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or DB_PATH or os.path.join(os.getcwd(), 'silvius_data.db')

def get_db():
    """Return a fresh sqlite3 connection so requests do not reuse a closed handle."""
    db_dir = os.path.dirname(_DB_PATH)
    try:
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
    except Exception:
        pass
    conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def execute_sql(sql, params=(), commit=False):
    """Execute SQL and return rows for SELECTs. Commits when requested."""
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(sql, params or ())
        if commit:
            conn.commit()
        sql_low = str(sql).lstrip().lower()
        if sql_low.startswith('select') or sql_low.startswith('pragma'):
            return cur.fetchall()
        return []
    finally:
        try:
            cur.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def fetch_one(sql, params=()):
    rows = execute_sql(sql, params)
    return rows[0] if rows else None


def scalar(sql, params=()):
    row = fetch_one(sql, params)
    if not row:
        return None
    try:
        return row[0]
    except Exception:
        return None


def ensure_basic_tables():
    """Create the minimum SQLite tables needed for landing, signup, and dashboard flows."""
    execute_sql('''
        CREATE TABLE IF NOT EXISTS subscribers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE,
            plan TEXT,
            join_date TEXT,
            last_engaged TEXT,
            status TEXT,
            verified_at TEXT,
            ab_version TEXT,
            visitor_id TEXT,
            topic_preference TEXT
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            finished_newsletter TEXT,
            raw_newsletter TEXT,
            sanitized_at TEXT,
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

    execute_sql('''
        CREATE TABLE IF NOT EXISTS landing_analytics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            page TEXT,
            visitor_id TEXT,
            event_name TEXT,
            created_at TEXT
        )
    ''', commit=True)


# Ensure basic tables exist
try:
    ensure_basic_tables()
except Exception:
    logger.debug('Failed to ensure core tables exist', exc_info=True)

def generate_article_batch(topic):
    """FINAL: Multi-Source 'First-Class Concierge' Aggregator.
    Pulls from multiple diverse sources per topic to guarantee redundancy 
    and true curation, blending them into a single intelligence feed.
    """
    import logging
    logger = logging.getLogger(__name__)
    logger.info("⚙️ Engaging Multi-Source Concierge for: %s", topic)
    topic_lower = (topic or '').lower()

    # --- MULTI-SOURCE ROUTING DICTIONARY ---
    feed_urls = {
        'food': [
            'https://www.seriouseats.com/feed',
            'https://www.eater.com/rss/index.xml',
            'https://www.reddit.com/r/foodnews/.rss'
        ],
        'travel': [
            'https://www.cntraveler.com/feed/rss',
            'https://www.nomadicmatt.com/travel-blog/feed/',
            'https://www.reddit.com/r/travel/.rss'
        ],
        'lifestyle': [
            'https://www.apartmenttherapy.com/rss',
            'https://kottke.org/index.xml',
            'https://www.reddit.com/r/minimalism/.rss'
        ],
        'productivity': [
            'https://lifehacker.com/feed/rss',
            'https://zenhabits.net/feed/',
            'https://www.reddit.com/r/productivity/.rss'
        ],
        'tech': [
            'https://techcrunch.com/feed/',
            'https://www.theverge.com/rss/index.xml',
            'https://www.wired.com/feed/rss'
        ],
        'general': [
            'https://feeds.a.dj.com/optin/rss/WSJcom/US/WorldNews',
            'https://www.reutersagency.com/feed/?best-topics=world-news',
            'https://www.reddit.com/r/news/.rss'
        ]
    }

    target_feeds = feed_urls.get('general')
    for key, url_list in feed_urls.items():
        if key in topic_lower:
            target_feeds = url_list
            break

    import feedparser
    import re
    import random
    import html
    import base64
    import requests
    from datetime import datetime as _dt
    from urllib.parse import urlparse
    
    # --- MULTI-SOURCE FETCH & BLEND ---
    all_entries = []
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36'
    }
    
    for feed_url in target_feeds:
        try:
            response = requests.get(feed_url, headers=headers, timeout=10)
            feed = feedparser.parse(response.content)
            
            # Extract domain name for curation attribution
            domain = urlparse(feed_url).netloc.replace('www.', '')
            
            for entry in getattr(feed, 'entries', [])[:10]:
                # Tag it with its origin
                try:
                    entry['silvius_source'] = domain
                except Exception:
                    try:
                        setattr(entry, 'silvius_source', domain)
                    except Exception:
                        pass
                all_entries.append(entry)
        except Exception as e:
            logger.warning(f"Failed to fetch from {feed_url}: {e}")
            continue

    if not all_entries:
        return [f"<p style='color: #94a3b8; font-family: Georgia, serif;'><i>Awaiting intelligence feeds for {topic}...</i></p>"] * 5

    # Shuffle the combined entries to create a truly curated, varied feel
    random.shuffle(all_entries)

    use_newspaper = True
    try:
        from newspaper import Article
    except Exception:
        use_newspaper = False

    # --- HELPER: LOCAL SVG GENERATOR ---
    def generate_svg_image(width, height):
        palettes = [
            ['#0f172a', '#1e293b', '#334155', '#10b981'], 
            ['#09090b', '#171717', '#27272a', '#3b82f6'], 
            ['#111827', '#262626', '#404040', '#8b5cf6'], 
            ['#18181b', '#27272a', '#3f3f46', '#f59e0b'], 
        ]
        colors = random.choice(palettes)
        shapes = ""
        for _ in range(random.randint(2, 5)):
            cx, cy = random.randint(10, 90), random.randint(10, 90)
            r = random.randint(10, 50)
            shapes += f'<circle cx="{cx}%" cy="{cy}%" r="{r}%" fill="{random.choice(colors[1:])}" opacity="{random.uniform(0.1, 0.4)}" />'
        for _ in range(random.randint(1, 3)):
            x, y, w, h = random.randint(0, 80), random.randint(0, 80), random.randint(20, 60), random.randint(20, 60)
            shapes += f'<rect x="{x}%" y="{y}%" width="{w}%" height="{h}%" fill="{random.choice(colors[1:])}" opacity="{random.uniform(0.05, 0.2)}" rx="5" />'

        svg_code = f'''
        <svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
            <defs>
                <linearGradient id="grad{random.randint(100,999)}" x1="0%" y1="0%" x2="100%" y2="100%" gradientTransform="rotate({random.randint(0,360)})">
                    <stop offset="0%" style="stop-color:{colors[0]};stop-opacity:1" />
                    <stop offset="100%" style="stop-color:{colors[1]};stop-opacity:1" />
                </linearGradient>
            </defs>
            <rect width="100%" height="100%" fill="url(#grad{random.randint(100,999)})" />
            {shapes}
            <filter id="noise">
                <feTurbulence type="fractalNoise" baseFrequency="0.8" numOctaves="4" stitchTiles="stitch"/>
                <feColorMatrix type="matrix" values="1 0 0 0 0, 0 1 0 0 0, 0 0 1 0 0, 0 0 0 0.1 0" />
            </filter>
            <rect width="100%" height="100%" filter="url(#noise)" opacity="0.4"/>
        </svg>
        '''
        b64_svg = base64.b64encode(svg_code.encode('utf-8')).decode('utf-8')
        return f"data:image/svg+xml;base64,{b64_svg}"

    # --- HELPER: 'DIAMOND MINER' TEXT EXTRACTION ---
    def extract_deep_content(link, paragraph_count=3):
        if not use_newspaper or not link or link == '#': return ""
        try:
            article = Article(link)
            article.download()
            article.parse()
            raw_text = article.text or ''
            paragraphs = [p.strip() for p in raw_text.split('\n\n') if len(p.strip()) > 30]
            if len(paragraphs) < 2: return ""
            
            max_length, best_index, window_size = 0, 0, min(paragraph_count, len(paragraphs))
            for i in range(len(paragraphs) - window_size + 1):
                cluster_length = sum(len(p) for p in paragraphs[i:i+window_size])
                if cluster_length > max_length:
                    max_length, best_index = cluster_length, i
                    
            return '<br><br>'.join(paragraphs[best_index : best_index + window_size])
        except Exception:
            return ""
            
    # --- HELPER: JUNK SCRUBBER ---
    def clean_junk_text(text):
        text = html.unescape(text).strip()
        if len(text) < 15 or text.lower() == 'comments':
            return "Full intelligence briefing and technical breakdown isolated at primary source due to active firewall parameters."
        return text

    # We will build exactly 5 distinct issues from our blended feed
    articles = []
    
    for i in range(min(5, len(all_entries))):
        master_html = ""
        
        top_image = generate_svg_image(800, 300)
        
        master_html += f'''
        <div class="briefing-document" style="max-width: 800px; margin: 0 auto; margin-bottom: 60px;">
            <div style="width: 100%; height: 300px; border-radius: 4px; overflow: hidden; margin-bottom: 40px; border: 1px solid #334155; position: relative;">
                <img src="{top_image}" style="width: 100%; height: 100%; object-fit: cover;" alt="Intelligence Mood">
                <div style="position: absolute; bottom: 10px; right: 15px; font-family: monospace; font-size: 0.65rem; color: rgba(255,255,255,0.6); letter-spacing: 2px;">SILVIUS // {topic.upper()}</div>
            </div>
            <div style="font-family: 'Georgia', serif; color: #e2e8f0; line-height: 1.8; font-size: 1.15rem;">
        '''

        # --- LEAD DISPATCH ---
        entry = all_entries[i]
        title = html.unescape(entry.get('title', 'Intelligence Update'))
        lead_link = entry.get('link', '#')
        origin = entry.get('silvius_source', 'Intelligence Network')
        
        lead_text = extract_deep_content(lead_link, 3)
                
        if not lead_text:
            raw_summary = entry.get('summary', 'Intelligence compiled.')
            clean_summary = re.sub(r'<[^<]+>', '', raw_summary)
            lead_text = clean_summary[:800] + '...'
            
        lead_text = clean_junk_text(lead_text)

        master_html += f'''
                <h2 style="font-size: 2.2rem; font-weight: normal; margin-bottom: 5px; color: #f8fafc;">{title}</h2>
                <p style="font-family: monospace; font-size: 0.75rem; color: #10b981; margin-bottom: 20px; border-bottom: 1px solid #334155; padding-bottom: 15px; text-transform: uppercase;">ORIGIN: {origin}</p>
                <p style="margin-bottom: 40px; text-align: justify; min-height: 100px;">
                    <span style="float: left; font-size: 3.5rem; line-height: 0.8; padding-top: 4px; padding-right: 8px; color: #10b981; font-weight: bold;">{lead_text[0]}</span>
                    {lead_text[1:]}
                </p>
        '''

        # --- SECONDARY DOSSIER ---
        next_entries = all_entries[i+1 : i+4]
        if next_entries:
            master_html += '''
                <div style="margin-top: 50px; margin-bottom: 40px;">
                    <h3 style="font-family: 'Inter', sans-serif; font-size: 0.85rem; text-transform: uppercase; letter-spacing: 3px; color: #10b981; margin-bottom: 30px;">Secondary Dossier</h3>
                    <div style="border-left: 2px solid #334155; padding-left: 20px;">
            '''
            
            for sub_entry in next_entries:
                st_title = html.unescape(sub_entry.get('title', ''))
                st_link = sub_entry.get('link', '#')
                st_origin = sub_entry.get('silvius_source', 'Network')
                if not st_title: continue
                
                st_text = extract_deep_content(st_link, 2)
                
                if not st_text:
                    st_raw = sub_entry.get('summary', '')
                    st_clean = re.sub(r'<[^<]+>', '', st_raw)
                    st_text = st_clean[:350] + '...'
                    
                st_text = clean_junk_text(st_text)
                thumb_img = generate_svg_image(80, 80)
                
                master_html += f'''
                        <div style="margin-bottom: 40px; clear: both; overflow: hidden;">
                            <img src="{thumb_img}" style="width: 80px; height: 80px; object-fit: cover; border-radius: 6px; float: left; margin-right: 20px; border: 1px solid #334155;" alt="Briefing Detail">
                            <h4 style="font-size: 1.3rem; font-weight: bold; color: #f8fafc; margin-top: -4px; margin-bottom: 5px; line-height: 1.3;">{st_title}</h4>
                            <p style="font-family: monospace; font-size: 0.65rem; color: #64748b; margin-bottom: 10px; text-transform: uppercase;">[ {st_origin} ]</p>
                            <div style="font-size: 1.05rem; color: #94a3b8; margin: 0; line-height: 1.6; text-align: justify;">{st_text}</div>
                        </div>
                '''
            master_html += "</div></div>"

        master_html += f"</div></div>"
        articles.append(master_html)
        
    return articles

def sanitize_newsletter_html(html_content):
    """Strip unsafe markup while preserving simple newsletter formatting."""
    content = str(html_content or '')
    if not content:
        return ''
    content = re.sub(r'(?is)<script[^>]*>.*?</script>', '', content)
    content = re.sub(r'(?is)<style[^>]*>.*?</style>', '', content)
    content = re.sub(r"\son\w+\s*=\s*(['\"])?.*?\1", '', content)
    content = re.sub(r"\s(href|src)\s*=\s*(['\"])\s*javascript:.*?\2", '', content, flags=re.I)

    # Prefer bleach when available for robust sanitization
    try:
        import bleach

        allowed_tags = [
            'a', 'article', 'blockquote', 'br', 'div', 'em', 'h1', 'h2', 'h3',
            'hr', 'img', 'li', 'ol', 'p', 'section', 'span', 'strong', 'sub', 'sup', 'ul'
        ]
        allowed_attrs = {
            '*': ['class', 'style'],
            'a': ['href', 'title', 'target', 'rel'],
            'img': ['src', 'alt', 'title', 'width', 'height'],
        }
        cleaned = bleach.clean(content, tags=allowed_tags, attributes=allowed_attrs, strip=True)
        try:
            cleaned = bleach.linkify(cleaned)
        except Exception:
            pass
        return cleaned.strip()
    except Exception:
        # Fallback: minimal stripping
        cleaned = re.sub(r'<[^>]+>', '', content)
        cleaned = re.sub(r'\s+', ' ', cleaned).strip()
        return cleaned


def seed_reservoir_if_empty(topic="General Intelligence"):
    ensure_basic_tables()
    count = scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,)) or 0

    if count < 1:
        logger.info("Executing Big Hunt for %s. Generating local context-aware batch...", topic)
        article_batch = generate_article_batch(topic)

        for content in article_batch:
            clean_content = sanitize_newsletter_html(content)
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (topic, clean_content, content, datetime.datetime.utcnow().isoformat() + "Z", str(datetime.date.today())),
                commit=True,
            )
        logger.info("Tank filled with %d premium issues for %s.", len(article_batch), topic)


# ========================== DELIVERY AGENT ==========================
def delivery_agent_send(target_email, subject, html_content):
    """Send an email via Resend.

    Default behaviour is FAIL-CLOSED: if `RESEND_API_KEY` is not configured,
    the delivery will be blocked and recorded. To explicitly allow simulated
    sends you must set `ALLOW_SIMULATE_DELIVERY=1` in the environment — this is
    intentionally opt-in and should not be used in production.
    """
    allow_sim = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1'
    resend_api_key = current_resend_api_key()

    if not resend_api_key:
        if allow_sim:
            logger.warning("SIMULATED SEND (explicitly allowed) to %s: %s", target_email, subject)
            try:
                execute_sql(
                    "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                    (target_email, subject, 'simulated', 'no_resend_key'),
                    commit=True,
                )
            except Exception:
                logger.debug("Failed to write simulated delivery log", exc_info=True)
            return True

        logger.error("Delivery blocked: RESEND_API_KEY not configured. Target=%s Subject=%s", target_email, subject)
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (target_email, subject, 'failed', 'resend_key_missing'),
                commit=True,
            )
        except Exception:
            logger.debug("Failed to write delivery log for blocked send", exc_info=True)
        return False

    try:
        from_address = os.environ.get('SENDER_EMAIL', 'Silvius Intelligence <briefings@silvius.world>')
        response = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {resend_api_key}", "Content-Type": "application/json"},
            json={"from": from_address, "to": [target_email], "subject": subject, "html": html_content, "reply_to": "support@silvius.world"},
            timeout=20,
        )

        provider_resp = (response.text or '')[:2000]
        ok = response.status_code in (200, 201)
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (target_email, subject, 'sent' if ok else 'failed', provider_resp),
                commit=True,
            )
        except Exception:
            logger.debug("Failed to write provider delivery log", exc_info=True)

        if ok:
            return True

        logger.error("Delivery Failed (provider): %s", provider_resp)
        return False
    except Exception as e:
        logger.exception("System Error during delivery")
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (target_email, subject, 'error', str(e)[:2000]),
                commit=True,
            )
        except Exception:
            logger.debug("Failed to write delivery exception log", exc_info=True)
        return False


# --- Simple static routes: root and admin aliases ---
@app.route('/')
def index():
    """Serves the main sales/landing page."""
    try:
        return send_from_directory(app.root_path, 'index.html')
    except Exception:
        try:
            return send_from_directory(os.path.join(app.root_path, 'templates'), 'index.html')
        except Exception:
            return make_response('<h1>Index not found</h1>', 404)


def _serve_admin_dashboard():
    candidates = [
        (os.path.join(app.root_path, 'templates'), 'admin.html'),
        (app.root_path, 'admin.html'),
        (app.root_path, 'Admin007X$.html'),
    ]
    for folder, name in candidates:
        try:
            if os.path.exists(os.path.join(folder, name)):
                return send_from_directory(folder, name)
        except Exception:
            continue
    return make_response('<h1>Admin dashboard not found</h1>', 404)


@app.route('/command-center')
def command_center():
    """Serves the secure Admin Dashboard."""
    return _serve_admin_dashboard()


@app.route('/admin')
@app.route('/admin.html')
def admin_ui():
    """Alias for the Admin Dashboard."""
    return _serve_admin_dashboard()


@app.route('/assets/<path:asset_path>')
def assets(asset_path):
    try:
        assets_dir = os.path.join(app.root_path, 'assets')
        return send_from_directory(assets_dir, asset_path)
    except Exception:
        return make_response('Not Found', 404)


@app.route('/<path:filename>')
def catch_all_static(filename):
    # Be conservative: only allow common static files from project root
    safe_ext = ('.html', '.css', '.js', '.png', '.jpg', '.jpeg', '.svg', '.ico', '.txt')
    if any(filename.endswith(ext) for ext in safe_ext):
        try:
            return send_from_directory(app.root_path, filename)
        except Exception:
            pass
    return make_response('Not Found', 404)


def _utc_now_iso():
    return datetime.datetime.utcnow().replace(microsecond=0).isoformat() + 'Z'


def _row_to_dict(row):
    if row is None:
        return None
    try:
        return {key: row[key] for key in row.keys()}
    except Exception:
        try:
            return dict(row)
        except Exception:
            return {'value': row}


def _extract_title_from_html(fragment):
    text = str(fragment or '')
    match = re.search(r'<h[12][^>]*>(.*?)</h[12]>', text, flags=re.I | re.S)
    if match:
        title = re.sub(r'<[^>]+>', ' ', match.group(1))
        title = re.sub(r'\s+', ' ', title).strip()
        if title:
            return title
    plain = re.sub(r'<[^>]+>', ' ', text)
    plain = re.sub(r'\s+', ' ', plain).strip()
    return plain[:80] if plain else 'Newsletter Edition'


def _parse_datetimeish(value):
    if value in (None, ''):
        return None
    text = str(value).strip()
    if not text:
        return None

    normalized = text.replace('Z', '+00:00')
    for candidate in (normalized, text):
        try:
            return datetime.datetime.fromisoformat(candidate)
        except Exception:
            pass

    for fmt in ('%Y-%m-%d', '%Y-%m-%d %H:%M:%S', '%a, %d %b %Y'):
        try:
            return datetime.datetime.strptime(text, fmt)
        except Exception:
            pass
    return None


def log_internal_comms(sender, message):
    payload = str(message or '')
    LAST_UPDATE['timestamp'] = _utc_now_iso()
    LAST_UPDATE['sender'] = str(sender or 'system')
    LAST_UPDATE['message'] = payload
    try:
        execute_sql(
            'INSERT INTO internal_comms (timestamp, sender, message) VALUES (?, ?, ?)',
            (LAST_UPDATE['timestamp'], LAST_UPDATE['sender'], payload),
            commit=True,
        )
    except Exception:
        logger.debug('Failed to write internal comms entry', exc_info=True)
    return LAST_UPDATE.copy()


def record_agent_audit(task, source='system', output='', agent='SYSTEM', compliance=100, reason='ok'):
    try:
        execute_sql(
            'INSERT INTO agent_audit (timestamp, agent, task, source, output, compliance, reason) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (_utc_now_iso(), agent, str(task or ''), str(source or ''), str(output or ''), int(compliance), str(reason or 'ok')),
            commit=True,
        )
    except Exception:
        logger.debug('Failed to write agent audit entry', exc_info=True)


def _system_counts():
    return {
        'subscribers': int(scalar('SELECT COUNT(*) FROM subscribers') or 0),
        'reservoir_total': int(scalar('SELECT COUNT(*) FROM content_reservoir') or 0),
        'reservoir_unused': int(scalar('SELECT COUNT(*) FROM content_reservoir WHERE COALESCE(is_used, 0) = 0') or 0),
        'delivery_logs': int(scalar('SELECT COUNT(*) FROM delivery_logs') or 0),
        'active_agents': int(scalar("SELECT COUNT(*) FROM agent_shifts WHERE COALESCE(status, 'active') = 'active'") or 0),
    }


def _recent_delivery_rows(limit=5):
    limit = max(1, min(int(limit or 5), 50))
    rows = execute_sql(
        f'SELECT target_email, subject, status, provider_response, created_at FROM delivery_logs ORDER BY id DESC LIMIT {limit}'
    ) or []
    deliveries = []
    for row in rows:
        deliveries.append({
            'target_email': row['target_email'] if hasattr(row, 'keys') else row[0],
            'subject': row['subject'] if hasattr(row, 'keys') else row[1],
            'status': row['status'] if hasattr(row, 'keys') else row[2],
            'provider_response': row['provider_response'] if hasattr(row, 'keys') else row[3],
            'created_at': row['created_at'] if hasattr(row, 'keys') else row[4],
        })
    return deliveries


def _insert_reservoir_batch(topic, count=5, mark_used=False):
    count = max(1, min(int(count or 5), 10))
    inserted = 0
    article_batch = generate_article_batch(topic)
    for content in article_batch[:count]:
        clean_content = sanitize_newsletter_html(content)
        execute_sql(
            'INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used, created_at) VALUES (?, ?, ?, ?, ?, ?)',
            (str(topic or 'General Intelligence'), clean_content, str(content or ''), _utc_now_iso(), 1 if mark_used else 0, _utc_now_iso()),
            commit=True,
        )
        inserted += 1
    log_internal_comms('SYSTEM', f'Reservoir updated for {topic}: inserted={inserted}')
    return inserted


def _select_delivery_article_id(topic='General Intelligence'):
    """Pick a deliverable issue for secure unlock emails.

    Prefer already-published issues, but fall back to the latest stored issue and
    mark it as used so the VIP portal can actually render something meaningful.
    """
    safe_topic = (str(topic or '').strip() or 'General Intelligence')
    queries = [
        ('SELECT id FROM content_reservoir WHERE COALESCE(is_used, 0) = 1 AND niche_topic = ? ORDER BY id DESC LIMIT 1', (safe_topic,)),
        ('SELECT id FROM content_reservoir WHERE COALESCE(is_used, 0) = 1 ORDER BY id DESC LIMIT 1', ()),
        ('SELECT id FROM content_reservoir WHERE niche_topic = ? ORDER BY id DESC LIMIT 1', (safe_topic,)),
        ('SELECT id FROM content_reservoir ORDER BY id DESC LIMIT 1', ()),
    ]

    article_id = None
    for sql, params in queries:
        row = fetch_one(sql, params)
        if row:
            article_id = row['id'] if hasattr(row, 'keys') else row[0]
            break

    if article_id is None:
        return '1'

    try:
        execute_sql('UPDATE content_reservoir SET is_used = 1 WHERE id = ?', (article_id,), commit=True)
    except Exception:
        logger.debug('Failed to mark delivery article as used', exc_info=True)

    return str(article_id)


def _build_unlock_email(email, topic='General Intelligence', article_id='1'):
    """Build the premium unlock email used by trial signup and resend flows."""
    safe_email = (str(email or '').strip().lower())
    safe_topic = (str(topic or '').strip() or 'General Intelligence')
    article_id = str(article_id or '1')
    frontend_base = (os.environ.get('FRONTEND_URL') or 'https://silvius.world').rstrip('/')
    token = base64.urlsafe_b64encode(f"{safe_email}|{article_id}".encode('utf-8')).decode('utf-8')
    portal_link = f"{frontend_base}/api/unlock-edition?token={token}&article={article_id}&accepted_terms=true"
    issue_label = f"Issue #{article_id}" if article_id.isdigit() else 'Your Edition'
    subject = f"Action Required: {issue_label} is Ready"
    html = f'''
    <div style="background-color: #0b1736; padding: 40px; font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif; color: #f8fafc; text-align: center;">
        <div style="max-width: 520px; margin: 0 auto; background-color: #1e293b; border-radius: 12px; overflow: hidden; box-shadow: 0 10px 24px rgba(0,0,0,0.35);">
            <div style="background-color: #10b981; padding: 22px;">
                <h1 style="margin: 0; color: #ffffff; font-size: 24px; letter-spacing: 1px; font-weight: 800;">SILVIUS EMPIRE</h1>
            </div>
            <div style="padding: 38px 30px;">
                <h2 style="margin: 0 0 18px 0; color: #f8fafc; font-size: 20px;">{issue_label} is Ready</h2>
                <p style="color: #cbd5e1; font-size: 16px; line-height: 1.7; margin: 0 0 28px 0;">
                    Your latest encrypted intelligence briefing on <strong>{safe_topic}</strong> has been successfully compiled and is waiting in your private portal.
                </p>
                <a href="{portal_link}" style="display: inline-block; background-color: #3b82f6; color: #ffffff; text-decoration: none; font-weight: 800; padding: 14px 28px; border-radius: 8px; font-size: 16px; text-transform: uppercase; letter-spacing: 1px;">Unlock My Edition</a>
            </div>
            <div style="background-color: #0f172a; padding: 15px; font-size: 12px; color: #94a3b8;">
                Confidential Intelligence Dispatch. Do not forward.
            </div>
        </div>
    </div>
    '''
    return subject, html


@app.route('/api/health')
def api_health():
    """Compatibility-friendly health probe.

    Many legacy front-end builds expect boolean `ok`, `version`, and `db` keys
    in addition to the newer fields. Return a minimal, backward-compatible
    payload so the admin UI can render properly without requiring front-end
    changes.
    """
    ensure_basic_tables()
    counts = _system_counts()
    version = os.environ.get('APP_VERSION') or os.environ.get('SILVIUS_VERSION') or '1.0.5-Alpha'
    db_name = os.path.basename(_DB_PATH) if _DB_PATH else 'unknown'
    return jsonify({
        'ok': True,
        'status': 'ok',
        'version': version,
        'db': db_name,
        'engine_state': ENGINE_STATE,
        'factory_enabled': FACTORY_ENABLED,
        'counts': counts,
    }), 200


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    # Allow preflight
    if request.method == 'OPTIONS':
        return make_response('', 200)

    payload = {}
    try:
        payload = request.get_json(force=True) or {}
    except Exception:
        payload = dict(request.form or request.values or {})

    email = (payload.get('email') or payload.get('address') or payload.get('target') or '').strip().lower()
    topic = (
        payload.get('preferred_topic')
        or payload.get('topic')
        or payload.get('interest')
        or 'General Intelligence'
    ).strip()
    if not email or '@' not in email:
        return jsonify({'error': 'valid email required'}), 400

    ensure_basic_tables()
    now = _utc_now_iso()
    try:
        execute_sql(
            'INSERT OR IGNORE INTO subscribers (email, plan, join_date, status, topic_preference) VALUES (?, ?, ?, ?, ?)',
            (email, 'trial', now, 'active', topic),
            commit=True,
        )
        execute_sql('UPDATE subscribers SET last_engaged = ?, topic_preference = ? WHERE email = ?', (now, topic, email), commit=True)
    except Exception:
        logger.debug('Failed to upsert subscriber', exc_info=True)

    seed_reservoir_if_empty(topic)
    article_id = _select_delivery_article_id(topic)
    subject, welcome_html = _build_unlock_email(email, topic, article_id)
    sent = delivery_agent_send(email, subject, welcome_html)
    log_internal_comms('TRIAL', f'start_trial email={email} topic={topic} article_id={article_id} sent={bool(sent)}')

    return jsonify({'status': 'ok', 'sent': bool(sent), 'edition_id': article_id}), 200


@app.route('/api/admin/seed-status')
@require_admin_key
def seed_status():
    counts = _system_counts()
    return jsonify({'seed_required': False, 'status': 'ready', 'unused_articles': counts.get('reservoir_unused', 0)}), 200


@app.route('/api/admin/force-fill-reservoir', methods=['POST'])
@require_admin_key
def force_fill_reservoir():
    topic = (request.args.get('topic') or request.form.get('topic') or 'General Intelligence')
    count = int(request.args.get('count') or request.form.get('count') or 5)
    inserted = _insert_reservoir_batch(topic, count, mark_used=False)
    return jsonify({'inserted': inserted, 'status': 'success', 'topic': topic}), 200


@app.route('/api/cron/trigger', methods=['POST'])
@require_admin_key
def cron_trigger():
    # Simple cron simulation: fill reservoir and return status
    topic = request.args.get('topic') or 'General Intelligence'
    seed_reservoir_if_empty(topic)
    return jsonify({'status': f'Cycle completed for {topic}'}), 200


@app.route('/api/admin/pump-water-tower', methods=['POST'])
@require_admin_key
def pump_water_tower():
    # Legacy alias — perform a reservoir seed
    topic = request.args.get('topic') or 'General Intelligence'
    logger.info("Admin action: pump_water_tower called for topic=%s by %s", topic, request.remote_addr)
    inserted = _insert_reservoir_batch(topic, count=3, mark_used=False)
    record_agent_audit('pump_water_tower', source='admin', output=f'inserted={inserted}')
    return jsonify({'status': 'ok', 'inserted': inserted}), 200


@app.route('/api/admin/run-cloud-scout', methods=['POST'])
@require_admin_key
def run_cloud_scout():
    logger.info("Admin action: run_cloud_scout called by %s", request.remote_addr)
    record_agent_audit('cloud_scout', source='admin', output='scout_started')
    return jsonify({'status': 'scout_started'}), 200


@app.route('/api/admin/resend-welcome', methods=['POST'])
@require_admin_key
def resend_welcome():
    # Robustly accept email from JSON body, form or query string
    data = {}
    try:
        if request.is_json:
            data = request.get_json(silent=True) or {}
    except Exception:
        data = {}
    # Merge form data (if any)
    try:
        if request.form:
            for k, v in request.form.items():
                if k not in data:
                    data[k] = v
    except Exception:
        pass

    email = (data.get('email') or request.args.get('email') or '').strip()
    if not email:
        return jsonify({'error': 'email required'}), 400

    logger.info("Admin action: resend_welcome called for %s by %s", email, request.remote_addr)
    topic = (
        data.get('preferred_topic')
        or data.get('topic')
        or scalar('SELECT topic_preference FROM subscribers WHERE email = ?', (email,))
        or 'General Intelligence'
    )
    article_id = _select_delivery_article_id(topic)
    subject, html_body = _build_unlock_email(email, topic, article_id)
    ok = delivery_agent_send(email, subject, html_body)
    log_internal_comms('API', f'resend_welcome email={email} topic={topic} article_id={article_id} ok={bool(ok)}')
    record_agent_audit('resend_welcome', source='admin', output=f'email={email};topic={topic};article_id={article_id}', agent='ADMIN')
    return jsonify({'status': 'resent' if ok else 'failed', 'email': email, 'edition_id': article_id}), 200 if ok else 500


@app.route('/api/admin/env-check', methods=['GET'])
@require_admin_key
def admin_env_check():
    """Return a quick diagnostic of critical environment variables and DB connectivity (admin-only)."""
    keys = {
        'RESEND_API_KEY_present': bool(current_resend_api_key()),
        'ALLOW_SIMULATE_DELIVERY': os.environ.get('ALLOW_SIMULATE_DELIVERY', ''),
        'ADMIN_API_KEY_present': bool(current_admin_api_key()),
        'DB_PATH': _DB_PATH,
    }
    db_ok = False
    try:
        execute_sql('SELECT 1', ())
        db_ok = True
    except Exception as e:
        logger.debug('DB check failed', exc_info=True)
        db_ok = False

    return jsonify({'env': keys, 'db_ok': db_ok}), 200


@app.route('/api/admin/login', methods=['POST'])
def admin_login():
    try:
        payload = request.get_json(force=True) or {}
    except Exception:
        payload = dict(request.form or request.values or {})
    key = (payload.get('key') or payload.get('admin_key') or request.headers.get('X-Admin-Key') or '').strip()
    if not key:
        return jsonify({'error': 'admin key required'}), 400
    if key == current_admin_api_key():
        session['admin'] = True
        return jsonify({'status': 'ok'}), 200
    return jsonify({'error': 'invalid key'}), 401


@app.route('/api/admin/logout', methods=['POST'])
def admin_logout():
    session.pop('admin', None)
    return jsonify({'status': 'logged_out'}), 200


if __name__ == '__main__':
    # Local dev runner
    port = int(os.environ.get('PORT') or 5000)
    app.run(host='0.0.0.0', port=port, debug=(LOG_LEVEL == logging.DEBUG))
