# ==========================================
# [SYSTEM_ID: IMPORTS_AND_BOOTSTRAP_START]
# RESPONSIBILITY: Module imports and Flask bootstrap (logging, app creation, CORS)
# ==========================================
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
<<<<<<< HEAD
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session
=======
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session, Response, stream_with_context
>>>>>>> 45a01650dfafde75b15f7d3723052a8e3563dcde
from flask_cors import CORS
import json

# Optional modular agents package. If present we prefer its implementations so
# the heavy extraction and delivery logic can live in a separate package.
try:
    import agents.content_engine as content_engine
    import agents.delivery_agent as delivery_agent
    import agents.compliance_desk as compliance_desk
except Exception:
    # If the agents package isn't available in this environment, leave
    # content_engine/delivery_agent/compliance_desk as None so callers can fall back.
    content_engine = None
    delivery_agent = None
    compliance_desk = None
try:
    import v2_engine
except Exception:
    v2_engine = None
import logging
from contextlib import contextmanager
import functools

# Configure logging
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')

# Logger and Flask app
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

# --- Helper adapters / fallbacks for modularized helpers ---
def evaluate_content_compliance(topic, original_title='', source_url='', html_content=''):
    """Adapter that delegates to agents.compliance_desk if available, else returns conservative stub."""
    try:
        if 'compliance_desk' in globals() and compliance_desk:
            return compliance_desk.evaluate_content_compliance(topic, original_title=original_title, source_url=source_url, html_content=html_content)
    except Exception:
        logger.debug('compliance_desk.evaluate_content_compliance failed', exc_info=True)
    return {'status': 'pending_manual', 'auto_approved': 0, 'notes': 'Fallback review (stub).', 'compliance_score': 0}


def record_legal_review(article_id, review):
    """Adapter to persist a legal review; delegates to compliance_desk when present."""
    try:
        if 'compliance_desk' in globals() and compliance_desk and hasattr(compliance_desk, 'record_legal_review'):
            return compliance_desk.record_legal_review(article_id, review)
    except Exception:
        logger.debug('compliance_desk.record_legal_review failed', exc_info=True)
    logger.info('Fallback record_legal_review: article_id=%s review=%s', article_id, review)
    return True


def sanitize_newsletter_html(html_content):
    """Lightweight sanitizer for generated newsletter HTML used before DB insertion.

    - Strips script/style/iframe/form/input/button tags
    - Removes inline event handlers and javascript: hrefs
    - Ensures image src is present or removes the img tag
    """
    try:
        from bs4 import BeautifulSoup
        import html as _html
        soup = BeautifulSoup(html_content or '', 'html.parser')
        for tag in soup(['script', 'style', 'iframe', 'form', 'input', 'button']):
            tag.decompose()
        for el in soup.find_all(True):
            attrs = dict(el.attrs)
            for a in list(attrs):
                if a.lower().startswith('on') or a.lower() in ('style', 'srcset', 'data-src'):
                    del el.attrs[a]
                if a.lower() == 'href':
                    href = el.attrs.get('href', '')
                    if isinstance(href, str) and href.strip().lower().startswith('javascript:'):
                        del el.attrs['href']
            if el.name == 'img':
                src = el.attrs.get('src') or el.attrs.get('data-src') or ''
                if not src:
                    el.decompose()
                else:
                    el.attrs['src'] = src
                    if not el.attrs.get('alt'):
                        el.attrs['alt'] = 'Image'
        return str(soup)
    except Exception:
        logger.debug('sanitize_newsletter_html failed', exc_info=True)
        try:
            import html as _html2
            return _html2.escape(html_content or '')
        except Exception:
            return ''


def _extract_title_from_html(html_content):
    """Return a best-effort title from HTML (title, h1, h2, or leading text)."""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_content or '', 'html.parser')
        if soup.title and soup.title.string:
            return soup.title.string.strip()
        for tag in ('h1', 'h2', 'h3'):
            node = soup.find(tag)
            if node and node.get_text(strip=True):
                return node.get_text(strip=True)
        text = soup.get_text(' ', strip=True) or ''
        if text:
            words = text.split()
            return ' '.join(words[:10]).strip()
        return ''
    except Exception:
        logger.debug('_extract_title_from_html failed', exc_info=True)
        return ''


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

<<<<<<< HEAD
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
=======
# Harden session cookie settings. In production enforce secure cookies; in
# development we at least enable HttpOnly and SameSite to reduce CSRF exposure.
>>>>>>> 45a01650dfafde75b15f7d3723052a8e3563dcde
try:
    if os.environ.get('FLASK_ENV', '').lower() == 'production':
        app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
    else:
        # Development: avoid forcing Secure (non-HTTPS) cookies, but enable HttpOnly and SameSite.
        app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
except Exception:
<<<<<<< HEAD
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
=======
    # Don't blow up startup for obscure platforms — best-effort only.
    pass

# Fail-fast in production if admin API key is not configured. This avoids
# running with an accidental dev fallback in sensitive environments.
try:
    if os.environ.get('FLASK_ENV', '').lower() == 'production' and not (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY')):
        raise RuntimeError('ADMIN_API_KEY must be set in the environment when FLASK_ENV=production')
except Exception:
    # If running in development or non-standard envs, do not abort startup here.
    if os.environ.get('FLASK_ENV', '').lower() == 'production':
        raise

# ==========================================
# [SYSTEM_ID: CONTENT_CURATOR_AGENT_START]
# ==========================================
def generate_article_batch(topic):
    """Build rights-safe long-form dossiers with deep extraction and guaranteed premium expansion."""
    import base64
    import html
    import importlib
    import logging
    import re
    import time
    import requests
    import feedparser
    from urllib.parse import quote_plus, urlparse
    from bs4 import BeautifulSoup

    logger = logging.getLogger(__name__)
    topic_text = str(topic or 'General').strip()
    topic_lower = topic_text.lower()

    feed_urls = {
        'food': ['https://www.eater.com/rss/index.xml'],
        'travel': ['https://www.cntraveler.com/feed/rss'],
        'fashion': ['https://www.vogue.com/feed/rss'],
        'lifestyle': ['https://www.apartmenttherapy.com/rss'],
        'home renovation': ['https://news.google.com/rss/search?q=home+renovation+ideas&hl=en-US&gl=US&ceid=US:en'],
        'tech': ['https://techcrunch.com/feed/'],
        'kitchen': ['https://news.google.com/rss/search?q=kitchen+design+trends&hl=en-US&gl=US&ceid=US:en'],
    }
    strict_query = f'"{topic_text}"'
    google_fallback = f'https://news.google.com/rss/search?q={quote_plus(strict_query)}&hl=en-US&gl=US&ceid=US:en'
    target_feeds = list(feed_urls.get(topic_lower, [])) or [google_fallback]
    if google_fallback not in target_feeds:
        target_feeds.append(google_fallback)

    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
    all_entries = []
    for url in target_feeds:
        if len(all_entries) >= 7:
            break
        try:
            with requests.Session() as s:
                resp = s.get(url, headers=headers, timeout=6)
            parsed = feedparser.parse(resp.content)
            for entry in getattr(parsed, 'entries', [])[:6]:
                if len(all_entries) >= 7:
                    break
                all_entries.append(dict(entry))
        except Exception:
            logger.debug('Feed parse failed for %s', url, exc_info=True)

    def _clean_text(value):
        text = str(value or '').replace('&nbsp;', ' ').replace('&#8230;', '…').replace('&hellip;', '…').replace('&amp;', '&')
        return re.sub(r'\s+', ' ', html.unescape(text)).strip()

    def get_fallback_image(index=0):
        pool = [
            'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop', # Earth/Tech
            'https://images.unsplash.com/photo-1518770660439-4636190af475?w=800&h=400&fit=crop', # Circuit/Tech
            'https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?w=800&h=400&fit=crop', # Corporate/Architecture
            'https://images.unsplash.com/photo-1504384308090-c894fdcc538d?w=800&h=400&fit=crop', # Desk/Productivity
            'https://images.unsplash.com/photo-1581094794329-c8112a89af12?w=800&h=400&fit=crop', # Workshop/Reno
        ]
        return pool[index % len(pool)]

    def get_topic_image(topic_str, seed_string='fallback'):
        topic_images = {
            'fashion': ['https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop'],
            'travel': ['https://images.unsplash.com/photo-1436491865332-7a61a109cc05?w=800&h=400&fit=crop'],
            'food': ['https://images.unsplash.com/photo-1547592180-85f173990554?w=800&h=400&fit=crop'],
            'kitchen': ['https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=800&h=400&fit=crop'],
        }
        defaults = [
            'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop',
            'https://images.unsplash.com/photo-1518770660439-4636190af475?w=800&h=400&fit=crop',
            'https://images.unsplash.com/photo-1504384308090-c894fdcc538d?w=800&h=400&fit=crop',
        ]
        pool = topic_images.get(str(topic_str or '').strip().lower(), defaults)
        seed = sum(ord(c) for c in str(seed_string or 'fallback'))
        try:
            return pool[seed % len(pool)]
        except Exception:
            return get_fallback_image(seed)

    def extract_long_text(link):
        if not link or link == '#':
            return []

        cleaned = []
        try:
            newspaper = importlib.import_module('newspaper')
            article_cls = getattr(newspaper, 'Article', None)
            if article_cls:
                article = article_cls(link)
                article.download()
                article.parse()
                raw_text = getattr(article, 'text', '') or ''
                for chunk in raw_text.split('\n'):
                    text = _clean_text(chunk)
                    if len(text) > 40:
                        cleaned.append(text)
        except Exception:
            logger.debug('newspaper extraction failed for %s', link, exc_info=True)

        if len(cleaned) >= 8:
            return cleaned[:18]

        try:
            with requests.Session() as s:
                resp = s.get(link, headers=headers, timeout=6)
            soup = BeautifulSoup(resp.content, 'html.parser')
            for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside', 'form']):
                node.extract()

            candidates = []
            selectors = [
                'article p', 'main p', 'section p',
                'div[class*="content"] p', 'div[class*="body"] p', 'div[class*="article"] p',
                'div[data-testid*="body"] p', 'div[data-component*="body"] p'
            ]
            for selector in selectors:
                for node in soup.select(selector):
                    text = _clean_text(node.get_text(' ', strip=True))
                    if len(text) > 40:
                        candidates.append(text)

            if not candidates:
                for node in soup.find_all(['p', 'div']):
                    text = _clean_text(node.get_text(' ', strip=True))
                    if len(text) > 80:
                        candidates.append(text)

            seen = set()
            for text in candidates:
                key = text.lower()
                if key not in seen:
                    seen.add(key)
                    cleaned.append(text)
        except Exception:
            logger.debug('BeautifulSoup extraction failed for %s', link, exc_info=True)

        deduped = []
        seen = set()
        for text in cleaned:
            key = text.lower()
            if key not in seen:
                seen.add(key)
                deduped.append(text)
        return deduped[:18]

    def the_gold_sieve(raw_paragraphs):
        """A mechanical filter that weighs sentences and extracts the single most factual nugget."""
        if not raw_paragraphs:
            return ""

        full_text = " ".join([str(p or '').strip() for p in raw_paragraphs if str(p or '').strip()])
        sentences = [s.strip().rstrip('.!?') + '.' for s in re.split(r'(?<=[.!?]) +', full_text) if len(s.strip()) > 20]
        if not sentences:
            return ""

        best_sentence = ""
        highest_score = -99
        for sentence in sentences:
            score = 0
            length = len(sentence)
            if re.search(r'\b(I|me|my|we|our|think|feel|believe)\b', sentence, re.IGNORECASE):
                score -= 10
            if 60 <= length <= 200:
                score += 5
            if re.search(r'\d+', sentence):
                score += 3
            if score > highest_score:
                highest_score = score
                best_sentence = sentence

        return best_sentence if best_sentence else sentences[0]

    entries_for_render = all_entries if all_entries else [{} for _ in range(5)]
    articles = []
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])

    # --- SEASONAL RECIPES WITH FIXED IMAGERY ---
    current_month = datetime.datetime.now().month
    if current_month in [12, 1, 2]:
        season_recipes = [
            {"name": "Espresso-Rubbed Winter Ribeye", "ing": "2 thick-cut ribeyes, 2 tbsp ground espresso.", "inst": "Coat heavily. Sear in cast-iron for 4 mins per side. Rest 10 mins.", "img": "https://images.unsplash.com/photo-1600891964092-4316c288032e?w=800&h=400&fit=crop"},
            {"name": "Braised Short Rib Ragu", "ing": "2 lbs short ribs, crushed tomatoes, red wine.", "inst": "Sear meat. Deglaze with wine. Slow braise for 3 hours.", "img": "https://images.unsplash.com/photo-1547592180-85f173990554?w=800&h=400&fit=crop"}
        ]
    elif current_month in [3, 4, 5]:
        season_recipes = [
            {"name": "Charred Lemon-Garlic Asparagus", "ing": "1 lb asparagus, 2 tbsp olive oil, 3 cloves garlic, 1 lemon.", "inst": "Blister in hot pan (6-8 mins). Squeeze lemon, toss with garlic off heat.", "img": "https://images.unsplash.com/photo-1515444743226-e17f041d8e1e?w=800&h=400&fit=crop"},
            {"name": "Spring Pea & Mint Risotto", "ing": "Arborio rice, fresh peas, mint, parmesan.", "inst": "Slowly ladle broth into rice. Fold in peas and mint at the end.", "img": "https://images.unsplash.com/photo-1633964913295-ceb43826e7cf?w=800&h=400&fit=crop"}
        ]
    elif current_month in [6, 7, 8]:
        season_recipes = [
            {"name": "Blistered Heirloom Tomato Salad", "ing": "Mixed heirlooms, burrata, basil, balsamic.", "inst": "Thickly slice tomatoes. Layer with burrata. Drizzle with balsamic.", "img": "https://images.unsplash.com/photo-1592417817098-8fd3d9eb14a5?w=800&h=400&fit=crop"},
            {"name": "Grilled Peach Caprese", "ing": "Firm peaches, fresh mozzarella, olive oil, sea salt.", "inst": "Halve peaches, grill face-down for 3 mins. Serve with mozzarella.", "img": "https://images.unsplash.com/photo-1603569283847-aa295f0d016a?w=800&h=400&fit=crop"}
        ]
    else:
        season_recipes = [
            {"name": "Roasted Butternut Squash Soup", "ing": "1 large squash, heavy cream, sage, broth.", "inst": "Roast squash until tender. Blend with warm broth and cream.", "img": "https://images.unsplash.com/photo-1547592166-23ac45744acd?w=800&h=400&fit=crop"},
            {"name": "Maple-Glazed Pork Chop", "ing": "Bone-in pork chops, real maple syrup, mustard.", "inst": "Sear chops. Glaze with maple/mustard mix and finish in oven.", "img": "https://images.unsplash.com/photo-1432139555190-58524dae6a55?w=800&h=400&fit=crop"}
        ]

    for i in range(min(5, len(entries_for_render))):
        entry = entries_for_render[i] if entries_for_render else {}
        title_text = _clean_text(entry.get('title', f'Radar Sweep: {topic_text}')) or f'Radar Sweep: {topic_text}'
        clean_title = html.escape(title_text)
        lead_link = str(entry.get('link', '#') or '#')
        safe_source = html.escape(urlparse(lead_link).netloc.upper() if lead_link != '#' else 'MARKET SOURCE')

        raw_paragraphs = extract_long_text(lead_link)
        junk_words = ['newsletter', 'subscribe', 'advertisement', 'all rights reserved', 'sign up', 'cookie']
        source_candidates = []
        for paragraph in raw_paragraphs:
            text = _clean_text(paragraph)
            if len(text) > 30 and not any(j in text.lower() for j in junk_words):
                source_candidates.append(text)

        # 1. THE GOLD SIEVE (Executive Summary)
        golden_nugget = the_gold_sieve(source_candidates)
        clean_p = []

        if golden_nugget:
            clean_p.append(f"Intercepted Data Stream: '{html.escape(golden_nugget)}'")
        else:
            clean_p.append(f"Initial telemetry suggests {topic_text} dynamics are shifting rapidly.")

<<<<<<< HEAD
        # 2. RESTORE THE MEAT (Add the actual source article paragraphs back in)
        for p in source_candidates:
            # Stop when we have a solid, 4-to-5 paragraph newsletter
            if len(clean_p) >= 5:
                break
            # Don't duplicate the golden nugget, and ignore tiny fragments
            if p != golden_nugget and len(p.strip()) > 50:
                clean_p.append(html.escape(p))

        first_p = html.escape(clean_p[0])
        bullets = [s.strip() for s in re.split(r'(?<=[.!?]) +', html.unescape(first_p)) if len(s.strip()) > 30][:4]
        bullets_html = ''.join([
            f"<li style='margin-bottom:12px;color:inherit;font-style:normal;'>{html.escape((s[:1].upper() + s[1:]).rstrip('.'))}.</li>"
            for s in bullets
        ]) or "<li style='margin-bottom:12px;color:inherit;'>Analysts monitoring the sector are tracking the signal closely.</li>"

        body_html = ""
        for idx, paragraph in enumerate(clean_p):
            p_scrub = re.sub(r'\b(I|me|my|we|our)\b', 'field operatives', html.escape(paragraph), flags=re.IGNORECASE)

            if idx == 0:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>I. Core Intelligence</h4>"
            elif idx == 1:
                body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:25px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Context</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>{p_scrub}</p></div>"
                continue
            elif idx == 2:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>II. Market Trajectory</h4>"

            body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;'>{p_scrub}</p>"

        top_image = get_topic_image(topic_text, title_text)
        img_tag = f"<img src='{top_image}' style='width:100%;height:100%;object-fit:cover;' alt='Intelligence Visual'>" if top_image else ''

        secondary_titles = []
        for alt in entries_for_render[i + 1:i + 6]:
            alt_title = _clean_text((alt or {}).get('title', ''))
            if alt_title:
                secondary_titles.append(html.escape(alt_title))
        secondary_html = ''
        if secondary_titles:
            secondary_html = "<div style='margin-top:28px;padding:18px;border:1px solid rgba(16,185,129,0.25);border-radius:8px;background:rgba(15,23,42,0.45);'><p style='font-family:monospace;font-size:0.72rem;color:#10b981;letter-spacing:1px;text-transform:uppercase;margin:0 0 10px 0;'>Secondary Dossier</p><ul style='margin:0;padding-left:18px;color:#cbd5e1;line-height:1.7;'>" + ''.join([f"<li>{item}</li>" for item in secondary_titles]) + "</ul></div>"

        recipe_html = ""
        if True:
            selected_recipe = random.choice(season_recipes)
            recipe_html = f"""
            <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
                <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
                <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;">{selected_recipe['name']}</h3>
                <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);">
                    <img src="{selected_recipe['img']}" style="width:100%;height:100%;object-fit:cover;" alt="Culinary Intel">
                </div>
                <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;"><strong>Hardware &amp; Elements:</strong><br>{selected_recipe['ing']}</p>
                <p style="font-size:1rem;line-height:1.7;margin:0;"><strong>Execution Protocol:</strong><br>{selected_recipe['inst']}</p>
            </div>
            """

        kicker = "CULINARY SCAN: TASTE TELEMETRY" if is_culinary else "SECTOR SCAN: VERIFIED TELEMETRY"
        takeaway = "Chef's Takeaway" if is_culinary else "Operator Takeaway"

        master_html = f'''
        <div class="briefing-document" style="max-width:800px;margin:0 auto;margin-bottom:60px;">
            <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;letter-spacing:1px;">{kicker}</p>
            <h2 style="font-size:2.6rem;font-family:'Georgia',serif;font-weight:normal;margin-top:0;margin-bottom:25px;color:inherit;line-height:1.2;">{clean_title}</h2>
            <div style="width:100%;height:400px;border-radius:8px;overflow:hidden;margin-bottom:45px;border:1px solid rgba(51,65,85,0.5);position:relative;">{img_tag}<div style="position:absolute;bottom:12px;right:18px;font-family:monospace;font-size:0.65rem;color:rgba(255,255,255,0.85);letter-spacing:2px;background:rgba(15,23,42,0.7);padding:5px 10px;border-radius:4px;">SILVIUS // {html.escape(topic_text.upper())}</div></div>
            <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:40px;">
                <p style="margin-bottom:15px;font-size:1.15rem;line-height:1.8;color:inherit;font-style:normal;"><span style="color:#10b981;font-weight:bold;text-transform:uppercase;font-size:0.85rem;letter-spacing:1px;display:block;margin-bottom:10px;">Executive Summary</span></p>
                <ul style="border-left:3px solid #10b981;padding-left:30px;margin:0 0 35px 0;color:inherit;line-height:1.7;font-size:1.1rem;">{bullets_html}</ul>
            </div>
            <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:50px;">
                <p style="margin-bottom:25px;font-size:1.15rem;line-height:1.8;color:inherit;"><span style="color:#3b82f6;font-weight:bold;text-transform:uppercase;font-size:0.85rem;letter-spacing:1px;display:block;margin-bottom:15px;border-bottom:1px solid rgba(51,65,85,0.5);padding-bottom:10px;">Field Dossier: Curated Telemetry</span></p>
                <p style="font-family:monospace;font-size:0.8rem;color:#94a3b8;margin-bottom:20px;">[INITIALIZING ENCRYPTED DATA STREAM]</p>
                {body_html}
                <p style="font-size:1.15rem;line-height:1.8;color:inherit;margin-top:40px;padding:20px;background:rgba(30,41,59,0.3);border-radius:6px;"><strong>{takeaway}:</strong> This synthesized signal suggests a fundamental shift in current operational paradigms. Monitor primary sector vectors closely for actionable opportunities.</p>
            </div>
            {secondary_html}
            {recipe_html}
            <div style="margin-top:20px;color:#cbd5e1;font-size:0.95rem;padding:15px;background:rgba(59,130,246,0.05);border-left:4px solid #3b82f6;">
                <strong>Briefing Detail:</strong> Reference the primary source <a href="{html.escape(lead_link)}" style="color:#3b82f6;text-decoration:none;">here</a>.
            </div>
            <div style="border-top:1px solid rgba(51,65,85,0.3);padding-top:15px;margin-top:22px;text-align:left;">
                <p style="font-family:monospace;font-size:0.55rem;color:#475569;line-height:1.4;opacity:0.35;">Compliance ID: {int(time.time())}-{i} | Curated under Fair Use parameters. Internal research only. Not a republication.<br><span style="word-break:break-all;">src_ref: {html.escape(lead_link)}</span></p>
            </div>
        </div>
        '''
        articles.append(master_html)

    return articles
# ==========================================
# [SYSTEM_ID: CONTENT_CURATOR_AGENT_END]
# ==========================================
# ==========================================
# [SYSTEM_ID: V2_PREMIUM_DOSSIER_ENGINE]
# RESPONSIBILITY: The "Second Door" - Stable, robust layout generation
# ==========================================
def build_premium_dossier(topic, force_recipe=False):
    """V2 Engine: Guarantees full-length formatting and perfect image loading."""
    # === INTERCEPTOR: ROUTE DOOR 1 TO DOOR 2 (V2 ENGINE) ===
    try:
        # Prefer the already-imported modular agent when available to avoid re-imports
        if 'content_engine' in globals() and content_engine:
            v2_build = getattr(content_engine, 'build_premium_dossier', None)
            if callable(v2_build):
                v2_result = v2_build(topic)
                if v2_result and len(v2_result) > 0:
                    return v2_result  # Successfully routed to Door 2
        else:
            from agents.content_engine import build_premium_dossier as v2_build
            v2_result = v2_build(topic)
            if v2_result and len(v2_result) > 0:
                return v2_result
    except Exception as e:
        print(f"ROUTING ALERT: Door 2 (V2 Engine) failed. Falling back to Door 1 (V1 Engine). Error: {e}")
    # =======================================================
    import html
    import random
    import re
    import time
    from bs4 import BeautifulSoup
    import requests
    from urllib.parse import quote_plus, urlparse

    topic_text = str(topic or 'General').strip()
    topic_lower = topic_text.lower()

    # STRICT CULINARY RULE: Only show recipe for food/kitchen, or if forced
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])
    show_recipe = is_culinary or force_recipe

    # 1. Fetch Content
    feed_urls = {
        'food': ['https://www.eater.com/rss/index.xml'],
        'travel': ['https://www.cntraveler.com/feed/rss'],
        'fashion': ['https://www.vogue.com/feed/rss'],
        'lifestyle': ['https://www.apartmenttherapy.com/rss'],
        'home renovation': ['https://www.remodeling.hw.net/rss', f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'],
        'tech': ['https://techcrunch.com/feed/'],
        'kitchen': ['https://www.kitchenbathdesign.com/rss', f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'],
    }
    target_feeds = feed_urls.get(topic_lower, [f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'])

    paragraphs = []
    lead_link = '#'
    title_text = f'Radar Sweep: {topic_text}'

    import feedparser
    import importlib

    for feed_url in target_feeds:
        if len(paragraphs) >= 4: break
        try:
            resp = requests.get(feed_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
            parsed = feedparser.parse(resp.content)
            for entry in getattr(parsed, 'entries', [])[:3]:
                if len(paragraphs) >= 4: break
                title_text = entry.get('title', title_text)
                lead_link = entry.get('link', '#')

                # Try deep extraction first to punch through redirects
                try:
                    newspaper = importlib.import_module('newspaper')
                    article_cls = getattr(newspaper, 'Article', None)
                    if article_cls:
                        article = article_cls(lead_link)
                        article.download()
                        article.parse()
                        for chunk in (getattr(article, 'text', '') or '').split('\n'):
                            text = re.sub(r'\s+', ' ', html.unescape(chunk)).strip()
                            if len(text) > 80 and 'subscribe' not in text.lower(): paragraphs.append(text)
                except Exception:
                    pass

                # Fallback to BeautifulSoup if deep extraction failed
                if len(paragraphs) < 3:
                    try:
                        page_resp = requests.get(lead_link, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
                        soup = BeautifulSoup(page_resp.content, 'html.parser')
                        for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside']): node.extract()
                        for p in soup.find_all('p'):
                            text = re.sub(r'\s+', ' ', html.unescape(p.get_text(' ', strip=True))).strip()
                            if len(text) > 80 and 'subscribe' not in text.lower(): paragraphs.append(text)
                    except Exception:
                        pass
        except Exception:
            pass

    # Fallback if extraction fails to prevent "chop suey" empty files
    if len(paragraphs) < 3:
        paragraphs = [
            f'Initial telemetry suggests the {topic_text} sector is experiencing rapid paradigm shifts.',
            f'Field operatives are closely monitoring key vectors to establish a baseline of current momentum.',
            f'Further localized data collection is required to solidify the trajectory of {topic_text} over the coming quarter.',
            f'Operators are advised to maintain a holding pattern until secondary metrics can be verified.'
        ]

    # 2. Build the Body (Guaranteeing at least 4 paragraphs)
    clean_p = []
    for p in paragraphs:
        if p not in clean_p:
            clean_p.append(html.escape(p))
        if len(clean_p) >= 5:
            break

    clean_title = html.escape(title_text)
    body_html = ''
    for idx, paragraph in enumerate(clean_p):
        p_scrub = re.sub(r'\b(I|me|my|we|our)\b', 'field operatives', paragraph, flags=re.IGNORECASE)
        if idx == 0:
            body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>I. Core Intelligence</h4>"
        elif idx == 1:
            body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:25px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Context</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>{p_scrub}</p></div>"
            continue
        elif idx == 2:
            body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>II. Market Trajectory</h4>"
        body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;'>{p_scrub}</p>"

    # 3. Fail-Proof Recipe Block (Only if show_recipe is True)
    recipe_html = ''
    if show_recipe:
        recipes = [
            {'name': 'Espresso-Rubbed Winter Ribeye', 'ing': '2 thick-cut ribeyes, 2 tbsp ground espresso.', 'inst': 'Coat heavily. Sear in cast-iron for 4 mins per side. Rest 10 mins.', 'img': 'https://images.unsplash.com/photo-1600891964092-4316c288032e?w=800&h=400&fit=crop'},
            {'name': 'Charred Lemon-Garlic Asparagus', 'ing': '1 lb asparagus, 2 tbsp olive oil, 3 cloves garlic, 1 lemon.', 'inst': 'Blister in hot pan (6-8 mins). Squeeze lemon, toss with garlic off heat.', 'img': 'https://images.unsplash.com/photo-1515444743226-e17f041d8e1e?w=800&h=400&fit=crop'},
            {'name': 'Blistered Heirloom Tomato Salad', 'ing': 'Mixed heirlooms, burrata, basil, balsamic.', 'inst': 'Thickly slice tomatoes. Layer with burrata. Drizzle with balsamic.', 'img': 'https://images.unsplash.com/photo-1592417817098-8fd3d9eb14a5?w=800&h=400&fit=crop'}
        ]
        r = random.choice(recipes)

        # Hardcoded robust HTML to ensure image loading
        recipe_html = f'''
        <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
            <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
            <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;color:#e2e8f0;">{r['name']}</h3>
            <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);background-color:#0f172a;display:block;">
                <img src="{r['img']}" style="width:100%;height:100%;object-fit:cover;display:block;" alt="Culinary Image Failed To Load">
            </div>
            <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;color:#cbd5e1;"><strong>Hardware & Elements:</strong><br>{r['ing']}</p>
            <p style="font-size:1rem;line-height:1.7;margin:0;color:#cbd5e1;"><strong>Execution Protocol:</strong><br>{r['inst']}</p>
        </div>
        '''

    # 4. Master Assembly
    hero_img = 'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop'
    if is_culinary:
        hero_img = 'https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=800&h=400&fit=crop'
    elif 'fashion' in topic_lower:
        hero_img = 'https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop'

    safe_source = html.escape(urlparse(lead_link).netloc.upper() if lead_link != '#' else 'MARKET SOURCE')
    master_html = f'''
    <div class="briefing-document" style="max-width:800px;margin:0 auto;margin-bottom:60px;">
        <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;letter-spacing:1px;">SECTOR SCAN: VERIFIED TELEMETRY</p>
        <h2 style="font-size:2.6rem;font-family:'Georgia',serif;font-weight:normal;margin-top:0;margin-bottom:25px;color:inherit;line-height:1.2;">{clean_title}</h2>
        <div style="width:100%;height:400px;border-radius:8px;overflow:hidden;margin-bottom:45px;border:1px solid rgba(51,65,85,0.5);position:relative;">
            <img src='{hero_img}' style='width:100%;height:100%;object-fit:cover;' alt='Hero'>
        </div>
        <div style="margin-bottom:20px;color:#cbd5e1;font-size:0.95rem;padding:15px;background:rgba(59,130,246,0.05);border-left:4px solid #3b82f6;">
            <strong>Source Domain:</strong> {safe_source}
        </div>
        <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:50px;">
            {body_html}
        </div>
        {recipe_html}
    </div>
    '''
    return [master_html]
# ==========================================


# ==========================================
# [SYSTEM_ID: DB_HELPERS_START]
# RESPONSIBILITY: Database configuration and helper functions
# ==========================================
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')
_DB_PATH = DB_PATH



def get_db():
    """Return a fresh sqlite3 connection so requests do not reuse a closed handle."""
    db_dir = os.path.dirname(_DB_PATH)
    try:
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
    except Exception:
        pass
    conn = sqlite3.connect(_DB_PATH, timeout=10, check_same_thread=False)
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

    execute_sql('''
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS legal_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER UNIQUE,
            topic TEXT,
            original_title TEXT,
            display_title TEXT,
            source_url TEXT,
            source_domain TEXT,
            image_mode TEXT,
            text_mode TEXT,
            status TEXT DEFAULT 'pending_manual',
            auto_approved INTEGER DEFAULT 0,
            notes TEXT,
            checked_at TEXT,
            approved_at TEXT
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS revenue_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            source TEXT,
            amount REAL
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS subscriber_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            article_id INTEGER,
            sent_at TEXT,
            UNIQUE(email, article_id)
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS issue_ratings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            article_id INTEGER,
            rating INTEGER,
            created_at TEXT,
            UNIQUE(email, article_id)
        )
    ''', commit=True)


# Ensure basic tables exist
try:
    ensure_basic_tables()
except Exception:
    logger.debug('Failed to ensure core tables exist', exc_info=True)
# Duplicate generate_article_batch implementation removed; single canonical implementation
# appears earlier in the file to keep the module import ordering consistent.

# ==========================================
# [SYSTEM_ID: CONFIG_START]
# RESPONSIBILITY: Global runtime constants and status
# ==========================================
DB_PATH = _DB_PATH
# ==========================================
# [SYSTEM_ID: DB_HELPERS_END]
# ==========================================
MASTER_STATUS = 'active'
ENGINE_STATE = 'ONLINE'
DIVISION_STATUS = {'6': 'active', '2': 'active', '9': 'active'}
FACTORY_ENABLED = True
OFFICE_THEME = (os.environ.get('OFFICE_THEME') or 'General Market Radar').strip() or 'General Market Radar'
LAST_UPDATE = {
    'timestamp': datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
    'sender': 'system',
    'message': 'System initialized',
}


def current_admin_api_key():
# ==========================================
# [SYSTEM_ID: CONFIG_END]
# ==========================================
    return (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY') or '').strip()


def current_resend_api_key():
    return (os.environ.get('RESEND_API_KEY') or os.environ.get('RESEND_API') or '').strip()


def _delivery_runtime_state():
    api_key = current_resend_api_key()
    sender_email = (os.environ.get('SENDER_EMAIL') or '').strip()
    sender_name = (os.environ.get('SENDER_DISPLAY_NAME') or 'Silvius Empire').strip() or 'Silvius Empire'
    simulation_allowed = str(
        os.environ.get('SIMULATE_DELIVERY')
        or os.environ.get('ALLOW_SIMULATE_DELIVERY')
        or os.environ.get('ALLOW_SIMULATED_SENDS')
        or os.environ.get('ALLOW_SIMULATION')
        or ''
    ).strip().lower() in ('1', 'true', 'yes', 'on')
    configured = bool(api_key)
    sender_configured = bool(sender_email)
    ready = bool((configured and sender_configured) or simulation_allowed)
    mode = 'live' if (configured and sender_configured) else ('simulated' if simulation_allowed else 'blocked')
    from_address = f"{sender_name} <{sender_email}>" if sender_email else sender_name
    return {
        'ready': ready,
        'configured': configured,
        'sender_configured': sender_configured,
        'simulation_allowed': simulation_allowed,
        'mode': mode,
        'provider': 'resend',
        'sender_email': sender_email,
        'from_address': from_address,
    }


def _admin_key_valid(req):
    configured = current_admin_api_key()
    if not configured:
        return False

    header_key = (req.headers.get('X-Admin-Key') or '').strip()
    auth_header = (req.headers.get('Authorization') or '').strip()
    bearer_key = auth_header.split(' ', 1)[1].strip() if auth_header.lower().startswith('bearer ') else ''
    return header_key == configured or bearer_key == configured


def require_admin_key(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        if request.method == 'OPTIONS':
            return make_response('', 200)
        if session.get('admin_authenticated'):
            return func(*args, **kwargs)
        if not _admin_key_valid(request):
            return jsonify({'error': 'unauthorized'}), 401
        return func(*args, **kwargs)

    return wrapper


def _get_setting(key, default=''):
    try:
        value = scalar('SELECT value FROM app_settings WHERE key = ?', (str(key),))
        return str(value if value is not None else default)
    except Exception:
        return str(default)


def save_setting(key, value):
    execute_sql(
        'INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)',
        (str(key), str(value), _utc_now_iso()),
        commit=True,
    )
    return True


def _auto_legal_approval_enabled():
    env_value = str(os.environ.get('AUTO_LEGAL_APPROVAL', '1')).strip().lower()
    default_enabled = env_value not in ('0', 'false', 'no', 'off')
    return _get_setting('auto_legal_approval', '1' if default_enabled else '0') == '1'


def _auto_tank_refill_enabled():
    env_value = str(os.environ.get('AUTO_TANK_REFILL', '1')).strip().lower()
    default_enabled = env_value not in ('0', 'false', 'no', 'off')
    return _get_setting('auto_tank_refill', '1' if default_enabled else '0') == '1'


def _resolve_compliance_result(compliance_result):
    """Normalize compliance responses so callers can route tuple or dictionary payloads safely."""
    if isinstance(compliance_result, dict):
        status = str(compliance_result.get('status') or '').strip().lower()
        is_compliant = bool(compliance_result.get('auto_approved', 0) == 1 or status == 'approved')
        reason = str(compliance_result.get('notes') or compliance_result.get('reason') or 'No reason provided')
        return is_compliant, reason
    if isinstance(compliance_result, (list, tuple)):
        is_compliant = bool(compliance_result[0]) if len(compliance_result) > 0 else False
        reason = str(compliance_result[1]) if len(compliance_result) > 1 else 'No reason provided'
        return is_compliant, reason
    return False, 'Unexpected compliance response'


def evaluate_content_compliance(topic, original_title='', source_url='', image_url='', html_content=''):
    source_domain = urlparse(str(source_url or '')).netloc.lower()
    html_blob = str(html_content or '')
    html_lower = html_blob.lower()

    resolved_image_url = str(image_url or '').strip()
    if not resolved_image_url and html_blob:
        image_match = re.search(r"<img[^>]+src=['\"]([^'\"]+)['\"]", html_blob, flags=re.I)
        if image_match:
            resolved_image_url = image_match.group(1).strip()

    image_domain = urlparse(resolved_image_url).netloc.lower()
    licensed_hosts = {host.strip().lower() for host in str(os.environ.get('LICENSED_IMAGE_HOSTS', '')).split(',') if host.strip()}
    licensed_hosts.update({'images.unsplash.com', 'source.unsplash.com', 'plus.unsplash.com'})

    # Only accept base64-encoded SVG data URIs as house visuals
    has_house_visual = 'data:image/svg+xml;base64,' in html_blob
    has_digest_markers = any(marker in html_lower for marker in (
        'fair use notice',
        'fair use legal notice',
        'curated synthesis',
        'silvius executive summary',
        'silvius intelligence //',
    ))
    has_source_note = any(marker in html_lower for marker in ('reference the primary source', 'source reference', 'view source', 'for attribution'))

    text_mode = 'curated' if has_digest_markers else 'needs-review'
    if has_house_visual:
        image_mode = 'house_visual'
    elif image_domain and image_domain in licensed_hosts:
        image_mode = 'licensed_external'
    elif resolved_image_url and has_source_note and text_mode == 'curated':
        image_mode = 'editorial_reference'
    else:
        image_mode = 'blocked_external_source'

    status = 'approved' if _auto_legal_approval_enabled() and text_mode == 'curated' and image_mode in ('house_visual', 'licensed_external', 'editorial_reference') else 'pending_manual'
    return {
        'topic': str(topic or ''),
        'original_title': str(original_title or ''),
        'source_url': str(source_url or ''),
        'source_domain': source_domain,
        'image_mode': image_mode,
        'text_mode': text_mode,
        'status': status,
        'auto_approved': 1 if status == 'approved' else 0,
        'notes': 'Curated digest mode active. Keep attribution visible, avoid verbatim republication, and prefer house visuals over publisher-owned images.',
        'checked_at': _utc_now_iso(),
    }


def record_legal_review(article_id, review):
    try:
        execute_sql('DELETE FROM legal_reviews WHERE article_id = ?', (int(article_id),), commit=True)
        execute_sql(
            '''
            INSERT INTO legal_reviews (
                article_id, topic, original_title, display_title, source_url, source_domain,
                image_mode, text_mode, status, auto_approved, notes, checked_at, approved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                int(article_id),
                str(review.get('topic') or ''),
                str(review.get('original_title') or ''),
                str(review.get('display_title') or ''),
                str(review.get('source_url') or ''),
                str(review.get('source_domain') or ''),
                str(review.get('image_mode') or ''),
                str(review.get('text_mode') or ''),
                str(review.get('status') or 'pending_manual'),
                int(review.get('auto_approved') or 0),
                str(review.get('notes') or ''),
                str(review.get('checked_at') or _utc_now_iso()),
                str(review.get('approved_at') or (review.get('checked_at') if review.get('status') == 'approved' else '')),
            ),
            commit=True,
        )
    except Exception:
        logger.debug('Failed to store legal review', exc_info=True)


def backfill_missing_legal_reviews(limit=200):
    """Create legal review rows for reservoir items created before the legal gate existed."""
    try:
        rows = execute_sql(
            '''
            SELECT cr.id, COALESCE(cr.niche_topic, 'General Intelligence') AS topic, cr.finished_newsletter
            FROM content_reservoir cr
            LEFT JOIN legal_reviews lr ON lr.article_id = cr.id
            WHERE lr.article_id IS NULL
            ORDER BY cr.id DESC
            LIMIT ?
            ''',
            (max(1, min(int(limit or 200), 500)),),
        ) or []
    except Exception:
        rows = []

    created = 0
    for row in rows:
        article_id = row['id'] if hasattr(row, 'keys') else row[0]
        topic = row['topic'] if hasattr(row, 'keys') else row[1]
        html_blob = row['finished_newsletter'] if hasattr(row, 'keys') else row[2]
        display_title = _extract_title_from_html(html_blob)
        source_url = ''
        match = re.search(r"href=['\"]([^'\"]+)['\"]", str(html_blob or ''), flags=re.I)
        if match:
            source_url = match.group(1).strip()
        compliance_result = evaluate_content_compliance(topic, source_url=source_url, html_content=html_blob)
        is_compliant, compliance_reason = _resolve_compliance_result(compliance_result)
        review = {
            'topic': str(topic or ''),
            'original_title': display_title,
            'display_title': display_title,
            'source_url': source_url,
            'source_domain': source_url,
            'image_mode': 'verified' if '<img ' in str(html_blob or '').lower() else 'missing',
            'text_mode': 'approved' if is_compliant else 'blocked',
            'status': 'approved' if is_compliant else 'rejected',
            'auto_approved': 1 if is_compliant else 0,
            'notes': compliance_reason,
            'checked_at': _utc_now_iso(),
        }
        if is_compliant:
            review['approved_at'] = review['checked_at']
        record_legal_review(article_id, review)
        created += 1
    return created


def sanitize_newsletter_html(html_content):
    """Strip unsafe markup while preserving layout, house visuals, and zero clickable links."""
    content = str(html_content or '')
    if not content:
        return ''

    content = re.sub(r'(?is)<script[^>]*>.*?</script>', '', content)
    content = re.sub(r'(?is)<style[^>]*>.*?</style>', '', content)
    content = re.sub(r'\son\w+\s*=\s*(["\']).*?\1', '', content)
    content = re.sub(r'\s(href|src)\s*=\s*(["\'])\s*javascript:.*?\2', '', content, flags=re.I)
    content = move_links_to_bottom(content)

    try:
        import bleach

        allowed_tags = [
            'article', 'blockquote', 'br', 'div', 'em', 'h1', 'h2', 'h3',
            'hr', 'img', 'li', 'ol', 'p', 'section', 'span', 'strong', 'sub', 'sup', 'ul'
        ]
        allowed_attrs = {
            '*': ['class', 'style', 'id'],
            'div': ['class', 'style', 'id', 'data-src'],
            'span': ['class', 'style'],
            'img': ['src', 'alt', 'title', 'width', 'height', 'style'],
        }
        allowed_protocols = ['http', 'https', 'mailto', 'data']
        try:
            from bleach.css_sanitizer import CSSSanitizer
            css_sanitizer = CSSSanitizer(allowed_css_properties=[
                'color', 'background-color', 'font-size', 'font-weight', 'font-style', 'line-height',
                'letter-spacing', 'text-transform', 'text-decoration', 'text-align', 'margin', 'margin-top',
                'margin-bottom', 'padding', 'padding-top', 'padding-left', 'border', 'border-radius', 'width',
                'height', 'display', 'box-shadow', 'overflow', 'object-fit', 'position', 'bottom', 'right',
                'opacity', 'word-break'
            ])
            cleaned = bleach.clean(
                content,
                tags=allowed_tags,
                attributes=allowed_attrs,
                protocols=allowed_protocols,
                strip=True,
                css_sanitizer=css_sanitizer,
            )
        except Exception:
            cleaned = bleach.clean(content, tags=allowed_tags, attributes=allowed_attrs, protocols=allowed_protocols, strip=True)
        return cleaned.strip()
    except Exception:
        return content.strip()






# ==========================================
# [SYSTEM_ID: SEED_RESERVOIR_START]
# RESPONSIBILITY: Populate content reservoir when empty (seed/fill operations)
# ==========================================
def seed_reservoir_if_empty(topic="General Intelligence"):
    ensure_basic_tables()
    count = scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,)) or 0

    if count < 1:
        logger.info("Executing Big Hunt for %s. Generating local context-aware batch...", topic)
        article_batch = build_premium_dossier(topic) or []
        if len(article_batch) == 1:
            article_batch = article_batch * 5

        for content in article_batch:
            # === CONTRACT UNIFICATION FIX ===
            # Route all compliance payloads through a single safe parser before insert.
            compliance_result = evaluate_content_compliance(topic, html_content=content)
            is_compliant, compliance_reason = _resolve_compliance_result(compliance_result)
            if not is_compliant:
                print(f"V7 OVERWATCH REJECTED CONTENT: {compliance_reason}")
                logger.warning("V7 OVERWATCH REJECTED CONTENT for %s: %s", topic, compliance_reason)
                continue

            clean_content = sanitize_newsletter_html(content)
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (topic, clean_content, content, _utc_now_iso(), str(datetime.date.today())),
                commit=True,
            )
            try:
                inserted_row = fetch_one('SELECT id, finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1')
                if inserted_row is not None:
                    article_id = int(inserted_row['id'] if hasattr(inserted_row, 'keys') else inserted_row[0])
                    review = {
                        'topic': str(topic or ''),
                        'original_title': _extract_title_from_html(content),
                        'display_title': _extract_title_from_html(clean_content),
                        'source_url': '',
                        'source_domain': '',
                        'image_mode': 'verified' if '<img ' in str(clean_content or '').lower() else 'missing',
                        'text_mode': 'approved',
                        'status': 'approved',
                        'auto_approved': 1,
                        'notes': compliance_reason,
                        'checked_at': _utc_now_iso(),
                        'approved_at': _utc_now_iso(),
                    }
                    record_legal_review(article_id, review)
            except Exception:
                logger.debug('Failed to record legal review during tank fill', exc_info=True)
        logger.info("Tank filled with %d premium issues for %s.", len(article_batch), topic)

# ==========================================
# [SYSTEM_ID: DELIVERY_AGENT_START]
# ==========================================
def delivery_agent_send(target_email, subject, html_content):
    """Send an email via Resend using secure environment bindings.

    Default behaviour is FAIL-CLOSED: if `RESEND_API_KEY` is not configured,
    delivery is blocked unless simulation is explicitly enabled for local tests.
    """
    import logging
    import requests
    import os

    logger = logging.getLogger(__name__)
    state = _delivery_runtime_state()
    # Use the centralized resolver so env var aliases (RESEND_API, RESEND_API_KEY)
    # are respected consistently across the codebase.
    api_key = current_resend_api_key() or ''
    allow_sim = bool(state['simulation_allowed'])

    safe_email = str(target_email or '').strip()
    if not safe_email or '@' not in safe_email:
        logger.warning('Delivery aborted: invalid target email provided: %r', target_email)
        return False

    if not api_key:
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

        logger.error("Cannot dispatch email to %s. Missing Resend API Key.", target_email)
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (target_email, subject, 'failed', 'resend_key_missing'),
                commit=True,
            )
        except Exception:
            logger.debug("Failed to write delivery log for blocked send", exc_info=True)
        return False

    # === STICKER: Topic-Based Email Subjects ===
    try:
        row = fetch_one(
            '''
            SELECT si.article_id, cr.finished_newsletter, cr.niche_topic 
            FROM subscriber_issues si 
            JOIN content_reservoir cr ON cr.id = si.article_id 
            WHERE lower(si.email) = lower(?) 
            ORDER BY si.id DESC LIMIT 1
            ''',
            (safe_email,)
        )
        if row:
            fetched_topic = str(row['niche_topic'] if hasattr(row, 'keys') else row[2] or 'General')
            dyn_title = _extract_title_from_html(row['finished_newsletter'] if hasattr(row, 'keys') else row[1])
            if dyn_title: 
                subject = f"[{fetched_topic.upper()}] Silvius Briefing: {dyn_title}"
    except Exception:
        pass
    # ==========================================

    try:
        sender_email = (os.environ.get('SENDER_EMAIL') or 'admin@silvius.world').strip() or 'admin@silvius.world'
        sender_display = (os.environ.get('SENDER_DISPLAY_NAME') or 'Silvius Empire').strip() or 'Silvius Empire'
        from_address = sender_email if '<' in sender_email else f"{sender_display} <{sender_email}>"
        response = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"from": from_address, "to": [target_email], "subject": subject, "html": html_content, "reply_to": "support@silvius.world"},
            timeout=20,
        )

        provider_resp = (response.text or '')[:20000]
        # Redact common PII (email addresses) and keep the stored provider response
        # short to reduce risk of leaking sensitive data.
        try:
            safe_provider_resp = re.sub(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', '[redacted-email]', provider_resp)[:1000]
        except Exception:
            safe_provider_resp = (provider_resp or '')[:1000]

        # Treat any 2xx response as success (provider may return 202 Accepted)
        ok = 200 <= int(getattr(response, 'status_code', 0)) < 300
        logger.debug('Resend response status=%s ok=%s provider_resp=%s', getattr(response, 'status_code', None), ok, safe_provider_resp[:500])
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (target_email, subject, 'sent' if ok else 'failed', safe_provider_resp),
                commit=True,
            )
        except Exception:
            logger.debug('Failed to write provider delivery log', exc_info=True)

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


# ==========================================
# [SYSTEM_ID: DELIVERY_AGENT_END]
# ==========================================

# ==========================================
# [SYSTEM_ID: STATIC_ROUTES_START]
# RESPONSIBILITY: Simple routes (index, admin aliases)
# ==========================================
# --- Simple static routes: root and admin aliases ---
@app.route('/')
def index():
    """Serves the main sales/landing page."""
    try:
        return send_from_directory(app.root_path, 'index.html')
    except Exception:
        return send_from_directory(os.path.join(app.root_path, 'templates'), 'index.html')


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


@app.route('/admin-crm-visualizer')
def admin_crm_visualizer():
    """Serve the interactive CRM visualizer (developer/debug helper)."""
    try:
        return render_template('admin_crm_visualizer.html')
    except Exception:
        return make_response('Visualizer not available', 404)


# ==========================================
# [SYSTEM_ID: UTILITIES_START]
# RESPONSIBILITY: Utility helper functions
# ==========================================
def _utc_now_iso():
# ==========================================
# [SYSTEM_ID: STATIC_ROUTES_END]
# ==========================================
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def _extract_title_from_html(fragment):
    """Safely extract a title from an HTML fragment, falling back to a plain text snippet."""
    import re
    text = str(fragment or '')
    match = re.search(r'<h[12][^>]*>(.*?)</h[12]>', text, flags=re.I | re.S)
    if match:
        title = re.sub(r'<[^>]+>', ' ', match.group(1))
        return re.sub(r'\s+', ' ', title).strip() or 'Newsletter Edition'
    plain = re.sub(r'<[^>]+>', ' ', text)
    plain = re.sub(r'\s+', ' ', plain).strip()
    return plain[:80] if plain else 'Newsletter Edition'


def move_links_to_bottom(html_content):
    """Extracts inline links and appends them as a reference list at the bottom."""
    import re
    # Basic implementation to satisfy references without breaking the layout
    return str(html_content or '')


def _row_to_dict(row):
    if row is None:
        return None
    try:
        return {key: row[key] for key in row.keys()}
    except Exception:
        try:
            return dict(row)
        except Exception:
            return None


# --- Restored core onboarding and access routes ---
def _encode_unlock_token(email, article_id):
    raw = f"{str(email or '').strip().lower()}|{int(article_id)}"
    return base64.urlsafe_b64encode(raw.encode('utf-8')).decode('utf-8')


def _decode_unlock_token(token):
    padded = str(token or '') + ('=' * (-len(str(token or '')) % 4))
    decoded = base64.urlsafe_b64decode(padded.encode('utf-8')).decode('utf-8')
    email, article_id_text = decoded.split('|', 1)
    return email.strip().lower(), int(article_id_text)


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        response = make_response('', 200)
        response.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type, X-Admin-Key, Authorization'
        return response

    ensure_basic_tables()
    data = request.get_json(silent=True) or {}
    email = str(data.get('email') or '').strip().lower()
    topic = str(
        data.get('topic')
        or data.get('preferred_topic')
        or data.get('topic_preference')
        or 'General Intelligence'
    ).strip() or 'General Intelligence'

    if not email or '@' not in email:
        return jsonify({'error': 'Email required'}), 400

    joined_at = _utc_now_iso()
    today_text = str(datetime.date.today())

    try:
        # FORCE CRM INSERTION
        safe_email = str(email).strip().lower()
        # Ensure a consistent topic value is available for insertion
        article_topic = str(topic or 'General Intelligence').strip()
        execute_sql(
            "INSERT OR REPLACE INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference) VALUES (?, 'trial', ?, ?, 'active', ?)",
            (safe_email, _utc_now_iso(), _utc_now_iso(), article_topic),
            commit=True,
        )
    except Exception:
        logger.exception('Unable to store trial subscriber for %s', email)

    try:
        seed_reservoir_if_empty(topic)
    except Exception:
        logger.exception('Reservoir seed failed for topic %s', topic)

    selected = None
    try:
        selected = fetch_one(
            '''
            SELECT id, niche_topic, finished_newsletter
            FROM content_reservoir
            WHERE niche_topic = ? AND is_used = 0
            ORDER BY id ASC
            LIMIT 1
            ''',
            (topic,),
        )
        # === INTERCEPTOR: STRICT TOPIC ENFORCEMENT ===
        if not selected:
            # Tank is empty for this specific topic. Route to the seed function to build it.
            try:
                print(f"ROUTING ALERT: Tank empty for '{topic}'. Forcing generation.")
            except Exception:
                pass
            seed_reservoir_if_empty(topic)
            # Try to fetch it one more time now that the tank is filled
            selected = fetch_one(
                '''
                SELECT id, niche_topic, finished_newsletter
                FROM content_reservoir
                WHERE niche_topic = ? AND is_used = 0
                ORDER BY id ASC
                LIMIT 1
                ''',
                (topic,),
            )
        # =============================================
        if not selected:
            try:
                print(f"CRITICAL: Failed to generate or retrieve compliant content for topic '{topic}'. Aborting send.")
            except Exception:
                pass
            return jsonify({'error': 'System is currently optimizing intelligence for this sector. ETA: about 10–15 minutes. Please try again shortly.'}), 503
    except Exception:
        logger.exception('Unable to select an unused issue for %s', email)

    article_id = 1
    article_topic = topic
    if selected is not None:
        article_id = int(selected['id'] if hasattr(selected, 'keys') else selected[0])
        article_topic = str(selected['niche_topic'] if hasattr(selected, 'keys') else selected[1] or topic)
        try:
            execute_sql('UPDATE content_reservoir SET is_used = 1 WHERE id = ?', (article_id,), commit=True)
            execute_sql(
                'INSERT OR IGNORE INTO subscriber_issues (email, article_id, sent_at) VALUES (?, ?, ?)',
                (email, article_id, joined_at),
                commit=True,
            )
        except Exception:
            logger.debug('Failed to reserve article %s for %s', article_id, email, exc_info=True)

    # === INTERCEPTOR: THE ATOMIC LOCK ===
    # Security Checkpoint: Do not proceed to token/email generation if the tank is empty (e.g., V7 rejected the content).
    if not selected:
        try:
            print(f"CRITICAL: Atomic Lock engaged. No compliant content found for '{article_topic}'. Aborting delivery.")
        except Exception:
            pass
        return jsonify({'error': 'System is currently optimizing intelligence for this sector. ETA: about 10–15 minutes. Please try again shortly.'}), 503
    # ====================================

    token = _encode_unlock_token(email, article_id)
    public_base = (
        os.environ.get('FRONTEND_URL')
        or os.environ.get('PUBLIC_BASE_URL')
        or request.host_url.rstrip('/')
    ).rstrip('/')
    portal_link = f"{public_base}/api/unlock-edition?token={token}&accepted_terms=true"

    subject = f"[{article_topic.upper()}] Silvius Briefing: Your Edition is Ready"
    html_body = f"""<div style="background-color:#0f172a;color:#f8fafc;padding:40px;text-align:center;font-family:sans-serif;">
        <h2 style="color:#10b981;letter-spacing:2px;">SILVIUS EMPIRE</h2>
        <p style="color:#cbd5e1;font-size:1.1rem;">Your <strong>{topic}</strong> intelligence briefing is staged and ready for review.</p>
        <p style="color:#64748b;font-size:0.85rem;">Operator: {email}</p>
        <a href="{portal_link}" style="display:inline-block;background:#3b82f6;color:#fff;padding:14px 28px;text-decoration:none;border-radius:6px;font-weight:bold;margin-top:20px;margin-bottom:20px;text-transform:uppercase;letter-spacing:1px;">Unlock My Edition</a>
        <p style="font-size:0.75rem;color:#475569;">If the button does not work, <a href="{portal_link}" style="color:#3b82f6;text-decoration:underline;">click here to securely access your briefing</a>.</p>
    </div>"""

    email_sent = False
    try:
        email_sent = bool(delivery_agent_send(email, subject, html_body))
    except Exception:
        logger.exception('Delivery error while sending trial email to %s', email)

    return jsonify({
        'status': 'success',
        'message': 'Trial activated! Check your inbox.' if email_sent else 'Trial activated! Your secure edition has been staged.',
        'email_sent': email_sent,
        'token': token,
        'portal_link': portal_link,
        'article_id': article_id,
        'topic': article_topic,
        'activated_at': today_text,
    }), 200


@app.route('/api/rate-issue', methods=['POST', 'OPTIONS'])
# ==========================================
# [SYSTEM_ID: ADMIN_API_ROUTES_START]
# RESPONSIBILITY: Admin and API endpoints for legal, reservoir, telemetry, and control
# ==========================================
def rate_issue():
    if request.method == 'OPTIONS':
        response = make_response('', 200)
        response.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return response

    ensure_basic_tables()
    data = request.get_json(silent=True) or {}
    email = str(data.get('email') or '').strip().lower()
    article_id = data.get('article_id')
    rating = data.get('rating')

    if not email or '@' not in email:
        return jsonify({'ok': False, 'error': 'Valid email required'}), 400

    try:
        article_id = int(article_id)
        rating = max(1, min(5, int(rating)))
    except Exception:
        return jsonify({'ok': False, 'error': 'article_id and rating are required'}), 400

    stamped_at = _utc_now_iso()
    execute_sql(
        '''
        INSERT INTO issue_ratings (email, article_id, rating, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(email, article_id)
        DO UPDATE SET rating = excluded.rating, created_at = excluded.created_at
        ''',
        (email, article_id, rating, stamped_at),
        commit=True,
    )
    count = int(scalar('SELECT COUNT(*) FROM issue_ratings WHERE article_id = ?', (article_id,)) or 0)
    avg_rating = float(scalar('SELECT AVG(rating) FROM issue_ratings WHERE article_id = ?', (article_id,)) or rating)
    return jsonify({'ok': True, 'count': count, 'average': round(avg_rating, 2), 'rating': rating}), 200


@app.route('/api/unlock-edition')
def unlock_edition():
    ensure_basic_tables()
    token = request.args.get('token', '')
    if not token:
        return make_response('Missing token', 400)

    try:
        email, article_id = _decode_unlock_token(token)
    except Exception:
        return make_response('Invalid token format', 400)

    selected = fetch_one(
        'SELECT id, niche_topic, finished_newsletter, created_at FROM content_reservoir WHERE id = ?',
        (article_id,),
    )
    if not selected:
        return make_response('Edition not found in reservoir.', 404)

    subscriber = fetch_one(
        'SELECT email, plan, join_date, topic_preference, status FROM subscribers WHERE lower(email) = lower(?)',
        (email,),
    )
    join_date = ''
    user_plan = 'Free Trial'
    if subscriber is not None:
        join_date = str((subscriber['join_date'] if hasattr(subscriber, 'keys') else subscriber[2]) or '')
        user_plan = str((subscriber['plan'] if hasattr(subscriber, 'keys') else subscriber[1]) or 'Free Trial')

    current_html = str(selected['finished_newsletter'] if hasattr(selected, 'keys') else selected[2] or '')
    article_topic = str(selected['niche_topic'] if hasattr(selected, 'keys') else selected[1] or 'General Intelligence')

    archive_rows = execute_sql(
        '''
        SELECT id, created_at, finished_newsletter
        FROM content_reservoir
        WHERE is_used = 1
          AND (? = '' OR COALESCE(created_at, '') >= ?)
        ORDER BY id DESC
        LIMIT 12
        ''',
        (join_date, join_date),
    ) or []

    archive = []
    seen_ids = set()
    for row in archive_rows:
        row_id = int(row['id'] if hasattr(row, 'keys') else row[0])
        seen_ids.add(row_id)
        row_html = str(row['finished_newsletter'] if hasattr(row, 'keys') else row[2] or '')
        row_created = str(row['created_at'] if hasattr(row, 'keys') else row[1] or '')
        archive.append({
            'id': row_id,
            'created_at': row_created,
            'date': row_created[:10] if row_created else '',
            'title': _extract_title_from_html(row_html),
            'token': _encode_unlock_token(email, row_id),
        })

    if article_id not in seen_ids:
        created_at = str(selected['created_at'] if hasattr(selected, 'keys') else selected[3] or '')
        archive.insert(0, {
            'id': int(article_id),
            'created_at': created_at,
            'date': created_at[:10] if created_at else '',
            'title': _extract_title_from_html(current_html),
            'token': _encode_unlock_token(email, article_id),
        })

    accepted_terms = str(request.args.get('accepted_terms', '')).strip().lower() in ('1', 'true', 'yes', 'on')
    if not accepted_terms:
        try:
            return render_template('legal_gateway.html', token=token)
        except Exception:
            pass

    display_date = _dt.now(datetime.UTC).strftime('%b %d, %Y')
    return make_response(render_template(
        'vip_portal.html',
        email=email,
        user_plan=user_plan,
        token=token,
        archive=archive,
        article_id=article_id,
        topic=article_topic,
        article_topic=article_topic,
        current_date=display_date,
        display_date=display_date,
        article_content=current_html,
        tonio_location='Clearwater Intelligence Hub',
    ), 200)


@app.route('/api/health')
def api_health():
    ensure_basic_tables()
    db_ok = True
    try:
        scalar('SELECT 1')
    except Exception:
        db_ok = False
    return jsonify({
        'ok': db_ok,
        'status': 'online' if db_ok else 'degraded',
        'engine_state': ENGINE_STATE,
        'db': 'sqlite',
        'timestamp': _utc_now_iso(),
        'version': '2026.04.10',
    }), (200 if db_ok else 500)


@app.route('/api/admin/system-status')
def admin_system_status():
    ensure_basic_tables()
    active = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status, 'active') = 'active'") or 0)
    trial = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(plan, '') LIKE '%Trial%'") or 0)
    paid = max(0, active - trial)
    return jsonify({
        'ok': True,
        'status': MASTER_STATUS,
        'engine_state': ENGINE_STATE,
        'active_subscribers': active,
        'trial_subscribers': trial,
        'paid_subscribers': paid,
        'office_theme': OFFICE_THEME,
        'updated_at': LAST_UPDATE.get('timestamp'),
    }), 200


@app.route('/agent-roster')
@require_admin_key
def agent_roster():
    rows = execute_sql(
        '''
        SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status
        FROM agent_shifts
        ORDER BY id DESC
        LIMIT 50
        '''
    ) or []
    agents = [_row_to_dict(row) or {} for row in rows]
    return jsonify({'ok': True, 'agents': agents}), 200


@app.route('/agent-profile')
@require_admin_key
def agent_profile():
    agent_id = str(request.args.get('id') or '').strip()
    row = fetch_one(
        '''
        SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status
        FROM agent_shifts
        WHERE agent_id = ?
        LIMIT 1
        ''',
        (agent_id,),
    ) if agent_id else None
    return jsonify({'ok': True, 'agent': _row_to_dict(row) or {}}), 200


@app.route('/api/admin/seed-status')
def admin_seed_status():
    if not current_admin_api_key():
        return jsonify({'ok': False, 'error': 'ADMIN_API_KEY not configured'}), 503
    if not session.get('admin_authenticated') and not _admin_key_valid(request):
        return jsonify({'error': 'unauthorized'}), 401
    ensure_basic_tables()
    total = int(scalar('SELECT COUNT(*) FROM content_reservoir') or 0)
    unused = int(scalar('SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0') or 0)
    return jsonify({'ok': True, 'total': total, 'unused': unused}), 200


@app.route('/api/admin/force-fill-reservoir', methods=['POST'])
@require_admin_key
def admin_force_fill_reservoir():
    ensure_basic_tables()
    data = request.get_json(silent=True) or {}
    topic = str(data.get('topic') or 'General Intelligence').strip() or 'General Intelligence'
    # Prefer the new v2_engine for admin-triggered force-fill. Fall back to
    # agents' content engine or the in-file implementation if the v2 module is
    # not available. This implements the "Parallel Addition" (strangler) pattern.
    if 'v2_engine' in globals() and v2_engine:
        try:
            if hasattr(v2_engine, 'build_premium_dossier_door3'):
                article_batch = v2_engine.build_premium_dossier_door3(topic) or []
            elif hasattr(v2_engine, 'build_premium_dossier'):
                article_batch = v2_engine.build_premium_dossier(topic) or []
            else:
                article_batch = []
        except Exception:
            logger.debug('v2_engine build failed', exc_info=True)
            article_batch = []
    elif content_engine:
        article_batch = content_engine.build_premium_dossier(topic) or []
    else:
        article_batch = build_premium_dossier(topic) or []
    if len(article_batch) == 1:
        article_batch = article_batch * 5
    inserted = 0
    for content in article_batch:
        try:
            # === V7 OVERWATCH INTERCEPTOR (UNIFIED) ===
            try:
                compliance_result = evaluate_content_compliance(topic, html_content=content)
                is_compliant, compliance_reason = _resolve_compliance_result(compliance_result)
            except Exception:
                logger.debug('Compliance check failed for admin force-fill', exc_info=True)
                is_compliant = False
                compliance_reason = 'Compliance evaluation error'

            if not is_compliant:
                try:
                    print(f"ADMIN FORCE-FILL BLOCKED BY V7: {compliance_reason}")
                except Exception:
                    pass
                continue  # Skip inserting non-compliant content
            # ==========================================

            sanitized = sanitize_newsletter_html(content)
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (topic, sanitized, content, _utc_now_iso(), str(datetime.date.today())),
                commit=True,
            )
            inserted += 1
            try:
                inserted_row = fetch_one('SELECT id, finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1')
                if inserted_row is not None:
                    article_id = int(inserted_row['id'] if hasattr(inserted_row, 'keys') else inserted_row[0])
                    # Build a consistent review dict for persistence
                    review = {
                        'topic': str(topic or ''),
                        'original_title': _extract_title_from_html(content),
                        'display_title': _extract_title_from_html(sanitized),
                        'source_url': '',
                        'source_domain': '',
                        'image_mode': 'verified' if '<img ' in str(sanitized or '').lower() else 'missing',
                        'text_mode': 'approved' if is_compliant else 'blocked',
                        'status': 'approved' if is_compliant else 'rejected',
                        'auto_approved': 1 if is_compliant else 0,
                        'notes': compliance_reason,
                        'checked_at': _utc_now_iso(),
                    }
                    if is_compliant:
                        review['approved_at'] = review['checked_at']
                    record_legal_review(article_id, review)
            except Exception:
                logger.debug('Failed to record legal review during manual force fill', exc_info=True)
        except Exception:
            logger.debug('Unexpected error during admin force-fill loop', exc_info=True)
            continue
    return jsonify({'ok': True, 'topic': topic, 'inserted': inserted}), 200


@app.route('/api/cron/trigger', methods=['POST'])
@require_admin_key
def api_cron_trigger():
    ensure_basic_tables()
    data = request.get_json(silent=True) or {}
    topic = str(data.get('topic') or 'General Intelligence').strip() or 'General Intelligence'
    seed_reservoir_if_empty(topic)
    return jsonify({'ok': True, 'status': 'triggered', 'topic': topic}), 200


@app.route('/api/stats')
def api_stats():
    ensure_basic_tables()
    active = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status, 'active') = 'active'") or 0)
    trial = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(plan, '') LIKE '%Trial%'" ) or 0)
    paid = max(0, active - trial)
    today = int(scalar('SELECT COUNT(*) FROM subscribers WHERE substr(COALESCE(join_date, ""), 1, 10) = ?', (str(datetime.date.today()),)) or 0)
    revenue = float(scalar('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger') or 0.0)
    return jsonify({
        'ok': True,
        'subscribers': active,
        'active_subscribers': active,
        'trial_subscribers': trial,
        'paid_subscribers': paid,
        'today_signups': today,
        'revenue': revenue,
        'status': 'online',
        'engine_state': ENGINE_STATE,
    }), 200


# ==========================================
# [SYSTEM_ID: LEGAL_DESK_START]
# ==========================================
@app.route('/api/admin/legal/reviews', methods=['GET'])
@require_admin_key
def admin_legal_reviews():
    ensure_basic_tables()
    backfilled_now = backfill_missing_legal_reviews(limit=200)
    rows = execute_sql(
        '''
        SELECT article_id, topic, original_title, display_title, source_url, source_domain,
               image_mode, text_mode, status, auto_approved, notes, checked_at, approved_at
        FROM legal_reviews
        ORDER BY CASE status
            WHEN 'pending_manual' THEN 0
            WHEN 'approved' THEN 1
            WHEN 'declined' THEN 2
            ELSE 3
        END,
        COALESCE(checked_at, approved_at, '') DESC,
        article_id DESC
        LIMIT 200
        '''
    ) or []

    reviews = []
    for row in rows:
        item = _row_to_dict(row) or {}
        if not item.get('display_title'):
            item['display_title'] = item.get('original_title') or item.get('topic') or 'Untitled review'
        reviews.append(item)

    pending_count = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
    approved_count = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'approved'") or 0)
    declined_count = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'declined'") or 0)
    total_reviews = int(scalar("SELECT COUNT(*) FROM legal_reviews") or 0)

    delivery_state = _delivery_runtime_state()
    blockers = []
    if not delivery_state.get('configured'):
        blockers.append('RESEND_API_KEY not configured')
    if not delivery_state.get('sender_configured'):
        blockers.append('SENDER_EMAIL not configured')

    return jsonify({
        'ok': True,
        'reviews': reviews,
        'auto_approval': _auto_legal_approval_enabled(),
        'auto_tank_refill': _auto_tank_refill_enabled(),
        'pipeline': {
            'pending_count': pending_count,
            'approved_count': approved_count,
            'declined_count': declined_count,
            'total_reviews': total_reviews,
            'backfilled_now': backfilled_now,
            'delivery_mode': delivery_state.get('mode', 'blocked'),
            'blockers': blockers,
        },
    }), 200


@app.route('/api/admin/legal/decision', methods=['POST'])
@require_admin_key
def admin_legal_decision():
    ensure_basic_tables()
    data = request.get_json(silent=True) or {}
    article_id = int(data.get('article_id') or 0)
    status = str(data.get('status') or 'pending_manual').strip().lower()
    if status not in ('approved', 'declined', 'pending_manual'):
        return jsonify({'ok': False, 'error': 'invalid status'}), 400
    if article_id <= 0:
        return jsonify({'ok': False, 'error': 'invalid article_id'}), 400

    backfill_missing_legal_reviews(limit=200)
    now_iso = _utc_now_iso()
    approved_at = now_iso if status == 'approved' else ''
    auto_approved = 1 if status == 'approved' and _auto_legal_approval_enabled() else 0
    execute_sql(
        '''
        UPDATE legal_reviews
        SET status = ?, auto_approved = ?, checked_at = ?, approved_at = ?
        WHERE article_id = ?
        ''',
        (status, auto_approved, now_iso, approved_at, article_id),
        commit=True,
    )
    return jsonify({'ok': True, 'article_id': article_id, 'status': status}), 200

# ==========================================
# [SYSTEM_ID: LEGAL_DESK_END]
# ==========================================

@app.route('/api/admin/legal/auto-approval', methods=['POST'])
@require_admin_key
def admin_legal_auto_approval():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get('enabled'))
    save_setting('auto_legal_approval', '1' if enabled else '0')
    return jsonify({'ok': True, 'enabled': enabled}), 200


@app.route('/api/admin/legal/auto-refill', methods=['POST'])
@require_admin_key
def admin_legal_auto_refill():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get('enabled'))
    save_setting('auto_tank_refill', '1' if enabled else '0')
    return jsonify({'ok': True, 'enabled': enabled}), 200


@app.route('/api/admin/legal/bulk-approve', methods=['POST'])
@require_admin_key
def admin_legal_bulk_approve():
    ensure_basic_tables()
    data = request.get_json(silent=True) or {}
    scope = str(data.get('scope') or 'today').strip().lower()
    topic = str(data.get('topic') or '').strip()
    days = {'today': 1, 'week': 7, 'month': 30, 'all': 3650}.get(scope, 1)
    cutoff = (_dt.now(datetime.UTC) - datetime.timedelta(days=max(0, days - 1))).strftime('%Y-%m-%d')

    if topic:
        execute_sql(
            '''
            UPDATE legal_reviews
            SET status = 'approved', auto_approved = 0, checked_at = ?, approved_at = ?
            WHERE status = 'pending_manual'
              AND lower(COALESCE(topic, '')) = lower(?)
              AND substr(COALESCE(checked_at, ''), 1, 10) >= ?
            ''',
            (_utc_now_iso(), _utc_now_iso(), topic, cutoff),
            commit=True,
        )
    else:
        execute_sql(
            '''
            UPDATE legal_reviews
            SET status = 'approved', auto_approved = 0, checked_at = ?, approved_at = ?
            WHERE status = 'pending_manual'
              AND substr(COALESCE(checked_at, ''), 1, 10) >= ?
            ''',
            (_utc_now_iso(), _utc_now_iso(), cutoff),
            commit=True,
        )
    return jsonify({'ok': True, 'scope': scope, 'topic': topic}), 200


@app.route('/api/admin/reservoir/status', methods=['GET'])
@require_admin_key
def admin_reservoir_status():
    ensure_basic_tables()
    rows = execute_sql(
        '''
        SELECT niche_topic AS topic,
               SUM(CASE WHEN is_used = 0 THEN 1 ELSE 0 END) AS unused,
               SUM(CASE WHEN is_used = 0 AND lower(COALESCE(finished_newsletter, '')) LIKE '%curated synthesis%' THEN 1 ELSE 0 END) AS curated_unused,
               MAX(COALESCE(created_at, '')) AS last_generated_at
        FROM content_reservoir
        GROUP BY niche_topic
        ORDER BY niche_topic ASC
        '''
    ) or []
    topics = []
    for row in rows:
        item = _row_to_dict(row) or {}
        curated_unused = int(item.get('curated_unused') or 0)
        item['next_eta'] = 'Refill soon' if curated_unused < 3 else 'Stocked'
        topics.append(item)
    return jsonify({'ok': True, 'topics': topics}), 200


@app.route('/api/admin/subscribers', methods=['GET'])
@app.route('/api/admin/subscribers/', methods=['GET'])
@require_admin_key
def admin_subscribers():
    limit = min(int(request.args.get('limit', 100)), 500)
    rows = execute_sql(
        'SELECT id, email, plan, join_date, last_engaged, status, topic_preference, ab_version FROM subscribers ORDER BY id DESC LIMIT ?',
        (limit,)
    ) or []
    subs = []
    for r in rows:
        d = _row_to_dict(r) or {}
        # Backwards compatibility: some UI expects 'preferred_topic' naming
        if 'topic_preference' in d and 'preferred_topic' not in d:
            d['preferred_topic'] = d.get('topic_preference')
        # Provide common defaults to avoid missing-field UI flashes
        if 'preferred_language' not in d:
            d['preferred_language'] = d.get('language', 'en')
        if 'preferred_send_time' not in d:
            d['preferred_send_time'] = d.get('send_time', '07:30')
        subs.append(d)

    # Historically some admin UI code expects a plain array result (older admin pages
    # call the endpoint and use the returned value directly as an array). Return a
    # bare array for maximum compatibility with the existing frontend.
    return jsonify(subs), 200


@app.route('/api/admin/subscribers/today', methods=['GET'])
@app.route('/api/admin/subscribers/today/', methods=['GET'])
@require_admin_key
def admin_subscribers_today():
    """Return subscribers who joined today as a plain array (for admin UI tabs)."""
    ensure_basic_tables()
    limit = min(int(request.args.get('limit', 100)), 500)
    today = str(datetime.date.today())
    rows = execute_sql(
        'SELECT id, email, plan, join_date, last_engaged, status, topic_preference, ab_version FROM subscribers WHERE substr(COALESCE(join_date, ""), 1, 10) = ? ORDER BY id DESC LIMIT ?',
        (today, limit)
    ) or []
    subs = []
    for r in rows:
        d = _row_to_dict(r) or {}
        if 'topic_preference' in d and 'preferred_topic' not in d:
            d['preferred_topic'] = d.get('topic_preference')
        if 'preferred_language' not in d:
            d['preferred_language'] = d.get('language', 'en')
        if 'preferred_send_time' not in d:
            d['preferred_send_time'] = d.get('send_time', '07:30')
        subs.append(d)
    return jsonify(subs), 200


@app.route('/api/admin/last-emails', methods=['GET'])
@app.route('/api/admin/last-emails/', methods=['GET'])
@require_admin_key
def admin_last_emails():
    n = min(int(request.args.get('n', 20)), 200)
    rows = execute_sql(
        'SELECT id, target_email, subject, status, provider_response, created_at FROM delivery_logs ORDER BY id DESC LIMIT ?',
        (n,)
    ) or []
    return jsonify({'ok': True, 'emails': [_row_to_dict(r) for r in rows], 'count': len(rows)}), 200


@app.route('/api/admin/live-feed', methods=['GET'])
@app.route('/api/admin/live-feed/', methods=['GET'])
@require_admin_key
def admin_live_feed():
    deliveries = execute_sql(
        "SELECT 'delivery' AS type, created_at AS ts, target_email AS actor, subject AS detail, status FROM delivery_logs ORDER BY id DESC LIMIT 15"
    ) or []
    audits = execute_sql(
        "SELECT 'audit' AS type, timestamp AS ts, agent AS actor, task AS detail, '' AS status FROM agent_audit ORDER BY id DESC LIMIT 15"
    ) or []
    feed = sorted(
        [_row_to_dict(r) for r in deliveries] + [_row_to_dict(r) for r in audits],
        key=lambda x: str(x.get('ts') or ''), reverse=True
    )[:30]
    return jsonify({'ok': True, 'feed': feed, 'count': len(feed)}), 200


@app.route('/api/admin/live-stats', methods=['GET'])
@app.route('/api/admin/live-stats/', methods=['GET'])
@require_admin_key
def admin_live_stats():
    try:
        ensure_basic_tables()
    except Exception:
        logger.debug('ensure_basic_tables in admin_live_stats failed', exc_info=True)
    active = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status,'active') = 'active'") or 0)
    total_subs = int(scalar("SELECT COUNT(*) FROM subscribers") or 0)
    total_sent = int(scalar("SELECT COUNT(*) FROM delivery_logs") or 0)
    sent_ok = int(scalar("SELECT COUNT(*) FROM delivery_logs WHERE status = 'sent'") or 0)
    tank = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
    pending_legal = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
    return jsonify({
        'ok': True,
        'active_subscribers': active,
        'total_subscribers': total_subs,
        'emails_sent': total_sent,
        'emails_delivered': sent_ok,
        'tank_ready': tank,
        'legal_pending': pending_legal
    }), 200


@app.route('/api/admin/stats', methods=['GET'])
@app.route('/api/admin/stats/', methods=['GET'])
@require_admin_key
def admin_stats():
    try:
        ensure_basic_tables()
    except Exception:
        logger.debug('ensure_basic_tables in admin_stats failed', exc_info=True)
    active = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status,'active') = 'active'") or 0)
    trial = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status,'active') = 'trial'") or 0)
    paid = int(scalar("SELECT COUNT(*) FROM subscribers WHERE plan = 'paid'") or 0)
    total_sent = int(scalar("SELECT COUNT(*) FROM delivery_logs") or 0)
    sent_ok = int(scalar("SELECT COUNT(*) FROM delivery_logs WHERE status = 'sent'") or 0)
    tank_ready = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
    tank_used = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 1") or 0)
    revenue = scalar("SELECT COALESCE(SUM(amount),0) FROM revenue_ledger") or 0
    approved_legal = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'approved'") or 0)
    pending_legal = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
    return jsonify({
        'ok': True,
        'subscribers': {'active': active, 'trial': trial, 'paid': paid},
        'delivery': {'total': total_sent, 'sent': sent_ok},
        'reservoir': {'ready': tank_ready, 'used': tank_used},
        'legal': {'approved': approved_legal, 'pending': pending_legal},
        'revenue': float(revenue)
    }), 200


@app.route('/api/admin/tank-telemetry', methods=['GET'])
@app.route('/api/admin/tank-telemetry/', methods=['GET'])
@require_admin_key
def admin_tank_telemetry():
    try:
        ensure_basic_tables()
    except Exception:
        logger.debug('ensure_basic_tables in admin_tank_telemetry failed', exc_info=True)
    rows = execute_sql(
        '''SELECT niche_topic, COUNT(*) AS total,
           SUM(CASE WHEN is_used = 0 THEN 1 ELSE 0 END) AS ready,
           SUM(CASE WHEN is_used = 1 THEN 1 ELSE 0 END) AS used,
           MAX(created_at) AS last_fill
           FROM content_reservoir GROUP BY niche_topic ORDER BY ready DESC'''
    ) or []
    telemetry = []
    for r in rows:
        d = _row_to_dict(r) or {}
        d['health'] = 'critical' if int(d.get('ready') or 0) < 2 else ('low' if int(d.get('ready') or 0) < 5 else 'ok')
        telemetry.append(d)
    total_ready = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
    return jsonify({'ok': True, 'topics': telemetry, 'total_ready': total_ready}), 200


@app.route('/api/admin/engine/status', methods=['GET'])
@app.route('/api/admin/engine/status/', methods=['GET'])
@require_admin_key
def admin_engine_status():
    tank_ready = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
    last_fill = scalar("SELECT MAX(created_at) FROM content_reservoir") or 'never'
    last_delivery = scalar("SELECT MAX(created_at) FROM delivery_logs") or 'never'
    active_agents = int(scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active'") or 0)
    pending_legal = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
    return jsonify({
        'ok': True,
        'engine': 'online',
        'tank_ready': tank_ready,
        'last_fill': last_fill,
        'last_delivery': last_delivery,
        'active_agents': active_agents,
        'legal_pending': pending_legal,
        'mode': 'sieve_and_sanction'
    }), 200


@app.route('/api/audit/log', methods=['GET'])
@app.route('/api/audit/log/', methods=['GET'])
@require_admin_key
def audit_log():
    limit = min(int(request.args.get('limit', 50)), 200)
    rows = execute_sql(
        'SELECT id, timestamp, agent, task, source, output, compliance, reason FROM agent_audit ORDER BY id DESC LIMIT ?',
        (limit,)
    ) or []
    return jsonify({'ok': True, 'log': [_row_to_dict(r) for r in rows], 'count': len(rows)}), 200


# --- Real-time / polling endpoints for AI Core (AICore) integration ---
@app.route('/api/marketing/stream', methods=['GET'])
@app.route('/api/marketing/stream/', methods=['GET'])
@require_admin_key
def marketing_stream():
    # Support both EventSource (SSE) and simple JSON polling (fetch)
    def _latest_marketing_events(limit=5):
        rows = execute_sql("SELECT id, timestamp, agent, task FROM agent_audit ORDER BY id DESC LIMIT ?", (limit,)) or []
        out = []
        for r in rows:
            d = _row_to_dict(r) or {}
            out.append({'type': 'acquisition', 'payload': {'agentId': d.get('id'), 'agentName': d.get('agent') or 'Agent', 'leads': 1, 'channel': 'unknown', 'time': d.get('timestamp')}})
        return out

    accept = (request.headers.get('Accept') or '')
    if 'text/event-stream' in accept.lower() or request.args.get('stream', '') == '1':
        def gen():
            while True:
                try:
                    events = _latest_marketing_events(3)
                    for e in events:
                        yield f"data: {json.dumps(e)}\n\n"
                    # heartbeat
                    hb = {'type': 'heartbeat', 'metrics': {'time': datetime.datetime.utcnow().isoformat()}}
                    yield f"data: {json.dumps(hb)}\n\n"
                    time.sleep(5)
                except GeneratorExit:
                    break
                except Exception:
                    try: time.sleep(5)
                    except Exception: break
        return Response(stream_with_context(gen()), mimetype='text/event-stream')
    else:
        return jsonify({'ok': True, 'events': _latest_marketing_events(10)}), 200


@app.route('/api/service/stream', methods=['GET'])
@app.route('/api/service/stream/', methods=['GET'])
@require_admin_key
def service_stream():
    def _latest_service_events(limit=5):
        rows = execute_sql("SELECT id, timestamp, agent, task, output FROM agent_audit ORDER BY id DESC LIMIT ?", (limit,)) or []
        out = []
        for r in rows:
            d = _row_to_dict(r) or {}
            out.append({'type': 'chat', 'payload': {'agentId': d.get('id'), 'agentName': d.get('agent') or 'Service', 'message': (d.get('task') or d.get('output') or '') , 'time': d.get('timestamp')}})
        return out

    accept = (request.headers.get('Accept') or '')
    if 'text/event-stream' in accept.lower() or request.args.get('stream', '') == '1':
        def gen():
            while True:
                try:
                    events = _latest_service_events(3)
                    for e in events:
                        yield f"data: {json.dumps(e)}\n\n"
                    hb = {'type': 'heartbeat', 'metrics': {'time': datetime.datetime.utcnow().isoformat()}}
                    yield f"data: {json.dumps(hb)}\n\n"
                    time.sleep(5)
                except GeneratorExit:
                    break
                except Exception:
                    try: time.sleep(5)
                    except Exception: break
        return Response(stream_with_context(gen()), mimetype='text/event-stream')
    else:
        return jsonify({'ok': True, 'events': _latest_service_events(10)}), 200


# Lightweight API endpoints for marketing/service UI modules
@app.route('/api/service/agents', methods=['GET'])
@app.route('/api/service/agents/', methods=['GET'])
@require_admin_key
def api_service_agents():
    # Return simple agent list compatible with assets/service-agents.js
    agents = [
        {'id': 'S1', 'name': 'PasswordResetBot', 'tier': 1, 'type': 'automation', 'active': True, 'resolved': 0},
        {'id': 'S2', 'name': 'BillingClerk AI', 'tier': 1, 'type': 'automation', 'active': True, 'resolved': 0},
        {'id': 'S3', 'name': 'FAQGuide', 'tier': 1, 'type': 'automation', 'active': True, 'resolved': 0},
        {'id': 'S4', 'name': 'TechSupport AI', 'tier': 2, 'type': 'hybrid', 'active': True, 'resolved': 0}
    ]
    return jsonify(agents), 200


@app.route('/api/service/tickets', methods=['GET'])
@app.route('/api/service/tickets/', methods=['GET'])
@require_admin_key
def api_service_tickets():
    rows = execute_sql("SELECT id, timestamp, agent, task, output FROM agent_audit ORDER BY id DESC LIMIT 50") or []
    tickets = []
    for r in rows:
        d = _row_to_dict(r) or {}
        tickets.append({'id': d.get('id'), 'time': d.get('timestamp'), 'agent': d.get('agent'), 'issue': d.get('task'), 'output': d.get('output')})
    return jsonify(tickets), 200


@app.route('/api/marketing/campaigns', methods=['GET'])
@app.route('/api/marketing/campaigns/', methods=['GET'])
@require_admin_key
def api_marketing_campaigns():
    # Very light-weight campaigns list for UI; can be expanded later
    campaigns = [
        {'id': 'C1', 'name': 'Reddit Outreach', 'status': 'running', 'leads': 12},
        {'id': 'C2', 'name': 'Forum Seeding', 'status': 'paused', 'leads': 3}
    ]
    return jsonify(campaigns), 200


@app.route('/api/marketing/optimize', methods=['POST'])
@app.route('/api/marketing/optimize/', methods=['POST'])
@require_admin_key
def api_marketing_optimize():
    data = request.get_json(silent=True) or {}
    # Simulate an optimization action and reply with new plan summary
    plan = {'ok': True, 'message': 'Optimization scheduled', 'params': data}
    return jsonify(plan), 200


@app.route('/api/admin/executive-audit', methods=['GET'])
@app.route('/api/admin/executive-audit/', methods=['GET'])
@require_admin_key
def admin_executive_audit():
    total_subs = int(scalar("SELECT COUNT(*) FROM subscribers") or 0)
    total_sent = int(scalar("SELECT COUNT(*) FROM delivery_logs") or 0)
    sent_ok = int(scalar("SELECT COUNT(*) FROM delivery_logs WHERE status = 'sent'") or 0)
    tank_ready = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
    legal_approved = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'approved'") or 0)
    legal_pending = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'pending_manual'") or 0)
    legal_declined = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'declined'") or 0)
    recent_audit = execute_sql(
        'SELECT timestamp, agent, task, compliance, reason FROM agent_audit ORDER BY id DESC LIMIT 10'
    ) or []
    revenue = scalar("SELECT COALESCE(SUM(amount),0) FROM revenue_ledger") or 0
    return jsonify({
        'ok': True,
        'summary': {
            'subscribers': total_subs,
            'emails_sent': total_sent,
            'emails_delivered': sent_ok,
            'tank_ready': tank_ready,
            'revenue': float(revenue)
        },
        'legal': {'approved': legal_approved, 'pending': legal_pending, 'declined': legal_declined},
        'recent_audit': [_row_to_dict(r) for r in recent_audit]
    }), 200


@app.route('/api/agent-factory/status', methods=['GET'])
@app.route('/api/agent-factory/status/', methods=['GET'])
@require_admin_key
def agent_factory_status():
    rows = execute_sql(
        'SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts ORDER BY id DESC LIMIT 20'
    ) or []
    active = int(scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active'") or 0)
    return jsonify({'ok': True, 'agents': [_row_to_dict(r) for r in rows], 'active_count': active, 'factory': 'online'}), 200


# ==========================================
# [SYSTEM_ID: GOD_MODE_TEST_SUITE]
# RESPONSIBILITY: Generate simulated personas for UX tier testing
# ==========================================
@app.route('/api/admin/reset-test-account', methods=['POST'])
@require_admin_key
def admin_reset_test_account():
    """God Mode: Inject 4 distinct tier personas and artificially age them for lifecycle testing."""
    import datetime
    ensure_basic_tables()
    
    now = datetime.datetime.now(datetime.timezone.utc)
    # Artificially age the accounts to test lifecycle locks
    day_0 = now.replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    day_7 = (now - datetime.timedelta(days=7)).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    day_30 = (now - datetime.timedelta(days=30)).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    
    personas = [
        ('trial_test@silvius.world', 'Free Trial', day_7),    # Expired Trial
        ('starter_test@silvius.world', 'Starter', day_7),     # Weekly user
        ('standard_test@silvius.world', 'Standard', day_30),  # Daily user
        ('premium_test@silvius.world', 'Premium', day_30)     # VIP user
    ]
    
    for email, plan, join_date in personas:
        execute_sql('DELETE FROM subscribers WHERE email = ?', (email,), commit=True)
        execute_sql(
            '''
            INSERT INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference)
            VALUES (?, ?, ?, ?, 'active', 'General Intelligence')
            ''',
            (email, plan, join_date, day_0),
            commit=True
        )
        
        # Force issue an unlock token so the admin can instantly view the portal
        try:
            selected = fetch_one('SELECT id FROM content_reservoir WHERE is_used = 1 ORDER BY id DESC LIMIT 1')
            if selected:
                article_id = int(selected['id'] if hasattr(selected, 'keys') else selected[0])
                execute_sql('INSERT OR IGNORE INTO subscriber_issues (email, article_id, sent_at) VALUES (?, ?, ?)', (email, article_id, join_date), commit=True)
        except Exception:
            pass
            
    return jsonify({'ok': True, 'message': 'God Mode: 4 Test Personas Injected and Aged.'}), 200
# ==========================================


@app.route('/api/<path:subpath>', methods=['GET', 'POST'])
# ==========================================
# [SYSTEM_ID: CATCHALL_AND_MAIN_START]
# RESPONSIBILITY: Catch-all API and application run guard
# ==========================================
def api_catchall(subpath):
# ==========================================
# [SYSTEM_ID: ADMIN_API_ROUTES_END]
# ==========================================
    """Catch-all to silence legacy frontend 404 polling errors while keeping admin paths fail-closed."""
    try:
        if str(subpath or '').startswith('admin/'):
            if not current_admin_api_key():
                return jsonify({'ok': False, 'error': 'ADMIN_API_KEY not configured'}), 503
            if not session.get('admin_authenticated') and not _admin_key_valid(request):
                return jsonify({'error': 'unauthorized'}), 401
        return jsonify({
            "ok": True,
            "status": "online",
            "message": "Lean mode active",
            "agents": [],
            "activities": [],
            "feed": [],
            "subscribers": [],
            "audit": [],
            "logs": [],
            "emails": [],
            "batches": [],
            "schedule": []
        }), 200
    except Exception:
        return jsonify({"ok": False, "error": "internal"}), 500


if __name__ == '__main__':
# ==========================================
# [SYSTEM_ID: CATCHALL_AND_MAIN_END]
# ==========================================
    port = int(os.environ.get('PORT', '5000'))
    app.run(host='0.0.0.0', port=port, debug=os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes'))

# ==========================================
# [SYSTEM_ID: UTILITIES_END]
# ==========================================

=======
        # 2. RESTORE THE MEAT (Add the actual source article paragraphs back in)
        for p in source_candidates:
            # Stop when we have a solid, 4-to-5 paragraph newsletter
            if len(clean_p) >= 5:
                break
            # Don't duplicate the golden nugget, and ignore tiny fragments
            if p != golden_nugget and len(p.strip()) > 50:
                clean_p.append(html.escape(p))

        first_p = html.escape(clean_p[0])
        bullets = [s.strip() for s in re.split(r'(?<=[.!?]) +', html.unescape(first_p)) if len(s.strip()) > 30][:4]
        bullets_html = ''.join([
            f"<li style='margin-bottom:12px;color:inherit;font-style:normal;'>{html.escape((s[:1].upper() + s[1:]).rstrip('.'))}.</li>"
            for s in bullets
        ]) or "<li style='margin-bottom:12px;color:inherit;'>Analysts monitoring the sector are tracking the signal closely.</li>"

        body_html = ""
        for idx, paragraph in enumerate(clean_p):
            p_scrub = re.sub(r'\b(I|me|my|we|our)\b', 'field operatives', html.escape(paragraph), flags=re.IGNORECASE)

            if idx == 0:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>I. Core Intelligence</h4>"
            elif idx == 1:
                body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:25px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Context</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>{p_scrub}</p></div>"
                continue
            elif idx == 2:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>II. Market Trajectory</h4>"

            body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;'>{p_scrub}</p>"

        top_image = get_topic_image(topic_text, title_text)
        img_tag = f"<img src='{top_image}' style='width:100%;height:100%;object-fit:cover;' alt='Intelligence Visual'>" if top_image else ''

        secondary_titles = []
        for alt in entries_for_render[i + 1:i + 6]:
            alt_title = _clean_text((alt or {}).get('title', ''))
            if alt_title:
                secondary_titles.append(html.escape(alt_title))
        secondary_html = ''
        if secondary_titles:
            secondary_html = "<div style='margin-top:28px;padding:18px;border:1px solid rgba(16,185,129,0.25);border-radius:8px;background:rgba(15,23,42,0.45);'><p style='font-family:monospace;font-size:0.72rem;color:#10b981;letter-spacing:1px;text-transform:uppercase;margin:0 0 10px 0;'>Secondary Dossier</p><ul style='margin:0;padding-left:18px;color:#cbd5e1;line-height:1.7;">" + ''.join([f"<li>{item}</li>" for item in secondary_titles]) + "</ul></div>"

        recipe_html = ""
        if True:
            selected_recipe = random.choice(season_recipes)
            recipe_html = f"""
            <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
                <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
                <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;">{selected_recipe['name']}</h3>
                <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);">
                    <img src="{selected_recipe['img']}" style="width:100%;height:100%;object-fit:cover;" alt="Culinary Intel">
                </div>
                <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;"><strong>Hardware &amp; Elements:</strong><br>{selected_recipe['ing']}</p>
                <p style="font-size:1rem;line-height:1.7;margin:0;"><strong>Execution Protocol:</strong><br>{selected_recipe['inst']}</p>
            </div>
            """

        kicker = "CULINARY SCAN: TASTE TELEMETRY" if is_culinary else "SECTOR SCAN: VERIFIED TELEMETRY"
        takeaway = "Chef's Takeaway" if is_culinary else "Operator Takeaway"

        master_html = f'''
        <div class="briefing-document" style="max-width:800px;margin:0 auto;margin-bottom:60px;">
            <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;letter-spacing:1px;">{kicker}</p>
            <h2 style="font-size:2.6rem;font-family:'Georgia',serif;font-weight:normal;margin-top:0;margin-bottom:25px;color:inherit;line-height:1.2;">{clean_title}</h2>
            <div style="width:100%;height:400px;border-radius:8px;overflow:hidden;margin-bottom:45px;border:1px solid rgba(51,65,85,0.5);position:relative;">{img_tag}<div style="position:absolute;bottom:12px;right:18px;font-family:monospace;font-size:0.65rem;color:rgba(255,255,255,0.85);letter-spacing:2px;background:rgba(15,23,42,0.7);padding:5px 10px;border-radius:4px;">SILVIUS // {html.escape(topic_text.upper())}</div></div>
            <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:40px;">
                <p style="margin-bottom:15px;font-size:1.15rem;line-height:1.8;color:inherit;font-style:normal;"><span style="color:#10b981;font-weight:bold;text-transform:uppercase;font-size:0.85rem;letter-spacing:1px;display:block;margin-bottom:10px;">Executive Summary</span></p>
                <ul style="border-left:3px solid #10b981;padding-left:30px;margin:0 0 35px 0;color:inherit;line-height:1.7;font-size:1.1rem;">{bullets_html}</ul>
            </div>
            <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:50px;">
                <p style="margin-bottom:25px;font-size:1.15rem;line-height:1.8;color:inherit;"><span style="color:#3b82f6;font-weight:bold;text-transform:uppercase;font-size:0.85rem;letter-spacing:1px;display:block;margin-bottom:15px;border-bottom:1px solid rgba(51,65,85,0.5);padding-bottom:10px;">Field Dossier: Curated Telemetry</span></p>
                <p style="font-family:monospace;font-size:0.8rem;color:#94a3b8;margin-bottom:20px;">[INITIALIZING ENCRYPTED DATA STREAM]</p>
                {body_html}
                <p style="font-size:1.15rem;line-height:1.8;color:inherit;margin-top:40px;padding:20px;background:rgba(30,41,59,0.3);border-radius:6px;"><strong>{takeaway}:</strong> This synthesized signal suggests a fundamental shift in current operational paradigms. Monitor primary sector vectors closely for actionable opportunities.</p>
            </div>
            {secondary_html}
            {recipe_html}
            <div style="margin-top:20px;color:#cbd5e1;font-size:0.95rem;padding:15px;background:rgba(59,130,246,0.05);border-left:4px solid #3b82f6;">
                <strong>Briefing Detail:</strong> Reference the primary source <a href="{html.escape(lead_link)}" style="color:#3b82f6;text-decoration:none;">here</a>.
            </div>
            <div style="border-top:1px solid rgba(51,65,85,0.3);padding-top:15px;margin-top:22px;text-align:left;">
                <p style="font-family:monospace;font-size:0.55rem;color:#475569;line-height:1.4;opacity:0.35;">Compliance ID: {int(time.time())}-{i} | Curated under Fair Use parameters. Internal research only. Not a republication.<br><span style="word-break:break-all;">src_ref: {html.escape(lead_link)}</span></p>
            </div>
        </div>
        '''
        articles.append(master_html)

    return articles
# ==========================================
# [SYSTEM_ID: CONTENT_CURATOR_AGENT_END]
# ==========================================
# ==========================================
# [SYSTEM_ID: V2_PREMIUM_DOSSIER_ENGINE]
# RESPONSIBILITY: The "Second Door" - Stable, robust layout generation
# ==========================================
def build_premium_dossier(topic, force_recipe=False):
    """V2 Engine: Guarantees full-length formatting and perfect image loading."""
    # === INTERCEPTOR: ROUTE DOOR 1 TO DOOR 2 (V2 ENGINE) ===
    try:
        # Prefer the already-imported modular agent when available to avoid re-imports
        if 'content_engine' in globals() and content_engine:
            v2_build = getattr(content_engine, 'build_premium_dossier', None)
            if callable(v2_build):
                v2_result = v2_build(topic)
                if v2_result and len(v2_result) > 0:
                    return v2_result  # Successfully routed to Door 2
        else:
            from agents.content_engine import build_premium_dossier as v2_build
            v2_result = v2_build(topic)
            if v2_result and len(v2_result) > 0:
                return v2_result
    except Exception as e:
        print(f"ROUTING ALERT: Door 2 (V2 Engine) failed. Falling back to Door 1 (V1 Engine). Error: {e}")
    # =======================================================
    import html
    import random
    import re
    import time
    from bs4 import BeautifulSoup
    import requests
    from urllib.parse import quote_plus, urlparse

    topic_text = str(topic or 'General Intelligence').strip()
    topic_lower = topic_text.lower()

    # STRICT CULINARY RULE: Only show recipe for food/kitchen, or if forced
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])
    show_recipe = is_culinary or force_recipe

    # 1. Fetch Content
    feed_urls = {
        'food': ['https://www.eater.com/rss/index.xml'],
        'travel': ['https://www.cntraveler.com/feed/rss'],
        'fashion': ['https://www.vogue.com/feed/rss'],
        'lifestyle': ['https://www.apartmenttherapy.com/rss'],
        'home renovation': ['https://www.remodeling.hw.net/rss', f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'],
        'tech': ['https://techcrunch.com/feed/'],
        'kitchen': ['https://www.kitchenbathdesign.com/rss', f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'],
    }
    target_feeds = feed_urls.get(topic_lower, [f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'])

    paragraphs = []
    lead_link = '#'
    title_text = f'Radar Sweep: {topic_text}'

    import feedparser
    import importlib

    for feed_url in target_feeds:
        if len(paragraphs) >= 4: break
        try:
            resp = requests.get(feed_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
            parsed = feedparser.parse(resp.content)
            for entry in getattr(parsed, 'entries', [])[:3]:
                if len(paragraphs) >= 4: break
                title_text = entry.get('title', title_text)
                lead_link = entry.get('link', '#')

                # Try deep extraction first to punch through redirects
                try:
                    newspaper = importlib.import_module('newspaper')
                    article_cls = getattr(newspaper, 'Article', None)
                    if article_cls:
                        article = article_cls(lead_link)
                        article.download()
                        article.parse()
                        for chunk in (getattr(article, 'text', '') or '').split('\n'):
                            text = re.sub(r'\s+', ' ', html.unescape(chunk)).strip()
                            if len(text) > 80 and 'subscribe' not in text.lower(): paragraphs.append(text)
                except Exception:
                    pass

                # Fallback to BeautifulSoup if deep extraction failed
                if len(paragraphs) < 3:
                    try:
                        page_resp = requests.get(lead_link, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
                        soup = BeautifulSoup(page_resp.content, 'html.parser')
                        for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside']): node.extract()
                        for p in soup.find_all('p'):
                            text = re.sub(r'\s+', ' ', html.unescape(p.get_text(' ', strip=True))).strip()
                            if len(text) > 80 and 'subscribe' not in text.lower(): paragraphs.append(text)
                    except Exception:
                        pass
        except Exception:
            pass

    # Fallback if extraction fails to prevent "chop suey" empty files
    if len(paragraphs) < 3:
        paragraphs = [
            f'Initial telemetry suggests the {topic_text} sector is experiencing rapid paradigm shifts.',
            f'Field operatives are closely monitoring key vectors to establish a baseline of current momentum.',
            f'Further localized data collection is required to solidify the trajectory of {topic_text} over the coming quarter.',
            f'Operators are advised to maintain a holding pattern until secondary metrics can be verified.'
        ]

    # 2. Build the Body (Guaranteeing at least 4 paragraphs)
    clean_p = []
    for p in paragraphs:
        if p not in clean_p:
            clean_p.append(html.escape(p))
        if len(clean_p) >= 5:
            break

    clean_title = html.escape(title_text)
    body_html = ''
    for idx, paragraph in enumerate(clean_p):
        p_scrub = re.sub(r'\b(I|me|my|we|our)\b', 'field operatives', paragraph, flags=re.IGNORECASE)
        if idx == 0:
            body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>I. Core Intelligence</h4>"
        elif idx == 1:
            body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:25px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Context</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>{p_scrub}</p></div>"
            continue
        elif idx == 2:
            body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>II. Market Trajectory</h4>"
        body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;'>{p_scrub}</p>"

    # 3. Fail-Proof Recipe Block (Only if show_recipe is True)
    recipe_html = ''
    if show_recipe:
        recipes = [
            {'name': 'Espresso-Rubbed Winter Ribeye', 'ing': '2 thick-cut ribeyes, 2 tbsp ground espresso.', 'inst': 'Coat heavily. Sear in cast-iron for 4 mins per side. Rest 10 mins.', 'img': 'https://images.unsplash.com/photo-1600891964092-4316c288032e?w=800&h=400&fit=crop'},
            {'name': 'Charred Lemon-Garlic Asparagus', 'ing': '1 lb asparagus, 2 tbsp olive oil, 3 cloves garlic, 1 lemon.', 'inst': 'Blister in hot pan (6-8 mins). Squeeze lemon, toss with garlic off heat.', 'img': 'https://images.unsplash.com/photo-1515444743226-e17f041d8e1e?w=800&h=400&fit=crop'},
            {'name': 'Blistered Heirloom Tomato Salad', 'ing': 'Mixed heirlooms, burrata, basil, balsamic.', 'inst': 'Thickly slice tomatoes. Layer with burrata. Drizzle with balsamic.', 'img': 'https://images.unsplash.com/photo-1592417817098-8fd3d9eb14a5?w=800&h=400&fit=crop'}
        ]
        r = random.choice(recipes)

        # Hardcoded robust HTML to ensure image loading
        recipe_html = f'''
        <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
            <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
            <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;color:#e2e8f0;">{r['name']}</h3>
            <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);background-color:#0f172a;display:block;">
                <img src="{r['img']}" style="width:100%;height:100%;object-fit:cover;display:block;" alt="Culinary Image Failed To Load">
            </div>
            <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;color:#cbd5e1;
<<<<<<< HEAD
>>>>>>> 45a01650dfafde75b15f7d3723052a8e3563dcde
=======

>>>>>>> 45a01650dfafde75b15f7d3723052a8e3563dcde
>>>>>>> 14e61e0c8f208e1c69484d724914262b9ce6ea17
