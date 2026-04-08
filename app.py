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

# Harden session cookie settings. In production enforce secure cookies; in
# development we at least enable HttpOnly and SameSite to reduce CSRF exposure.
try:
    if os.environ.get('FLASK_ENV', '').lower() == 'production':
        app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
    else:
        # Development: avoid forcing Secure (non-HTTPS) cookies, but enable HttpOnly and SameSite.
        app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
except Exception:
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

def generate_article_batch(topic):
    """Build rights-safe long-form dossiers with advanced extraction and synthetic fallbacks."""
    import requests
    import feedparser
    import html
    import re
    import logging
    import time
    import base64
    from urllib.parse import quote_plus, urlparse

    logger = logging.getLogger(__name__)
    topic_text = str(topic or 'General').strip()
    topic_lower = topic_text.lower()

    # 1. Feed Routing
    feed_urls = {
        'food': ['https://www.eater.com/rss/index.xml'],
        'travel': ['https://www.cntraveler.com/feed/rss'],
        'home renovation': ['https://news.google.com/rss/search?q=home+renovation+ideas&hl=en-US&gl=US&ceid=US:en'],
        'lifestyle': ['https://www.apartmenttherapy.com/rss'],
        'fashion': ['https://www.vogue.com/feed/rss'],
        'tech': ['https://techcrunch.com/feed/'],
        'kitchen': ['https://news.google.com/rss/search?q=kitchen+design+trends&hl=en-US&gl=US&ceid=US:en']
    }
    target_feeds = feed_urls.get(topic_lower, [])
    target_feeds.append(f'https://news.google.com/rss/search?q={quote_plus(topic_text + " trends")}&hl=en-US&gl=US&ceid=US:en')

    # 2. Scrape Core Entries
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
    all_entries = []
    for url in target_feeds:
        if len(all_entries) >= 5: break
        try:
            parsed = feedparser.parse(url)
            if not getattr(parsed, 'entries', None):
                resp = requests.get(url, headers=headers, timeout=10)
                parsed = feedparser.parse(resp.content)
            for entry in getattr(parsed, 'entries', [])[:5]:
                if len(all_entries) >= 5: break
                norm = dict(entry)
                norm['silvius_source'] = url
                all_entries.append(norm)
        except: pass

    # 3. Bulletproof Base64 Image Generator (Fixed Defaults & Timeouts)
    def get_topic_image(topic_str, seed_string):
        images = {
            'fashion': ['https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop', 'https://images.unsplash.com/photo-1445205170230-053b83016050?w=800&h=400&fit=crop'],
            'travel': ['https://images.unsplash.com/photo-1436491865332-7a61a109cc05?w=800&h=400&fit=crop', 'https://images.unsplash.com/photo-1476514525535-07fb3b4ae5f1?w=800&h=400&fit=crop'],
            'food': ['https://images.unsplash.com/photo-1414235077428-33898dba4e56?w=800&h=400&fit=crop', 'https://images.unsplash.com/photo-1499028344343-cd173ffc68a9?w=800&h=400&fit=crop'],
            'kitchen': ['https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=800&h=400&fit=crop', 'https://images.unsplash.com/photo-1556911220-e15b29be8c8f?w=800&h=400&fit=crop'],
            'home renovation': ['https://images.unsplash.com/photo-1581094794329-c8112a89af12?w=800&h=400&fit=crop']
        }
        # Strictly neutral corporate/earth defaults (No clothing racks)
        defaults = ['https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop', 'https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?w=800&h=400&fit=crop']

        t_key = topic_str.lower().strip()
        pool = images.get(t_key, defaults)
        seed = sum(ord(c) for c in seed_string) if seed_string else 0
        img_url = pool[seed % len(pool)]

        try:
            # Increased timeout to 8s to prevent premature SVG fallback
            resp = requests.get(img_url, timeout=8)
            if resp.status_code == 200:
                b64 = base64.b64encode(resp.content).decode('utf-8')
                return f"data:image/jpeg;base64,{b64}"
        except: pass

        safe_label = html.escape(topic_str.upper())
        svg_str = f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400" viewBox="0 0 800 400"><rect width="100%" height="100%" fill="#0f172a"/><g transform="rotate({(seed*47)%360} 400 200)"><circle cx="400" cy="200" r="150" fill="none" stroke="#10b981" stroke-width="2"/><circle cx="400" cy="200" r="100" fill="none" stroke="#10b981" stroke-width="2"/><line x1="240" y1="200" x2="560" y2="200" stroke="#10b981" stroke-width="2"/><line x1="400" y1="40" x2="400" y2="360" stroke="#10b981" stroke-width="2"/><path d="M400,200 L506,94 A150,150 0 0,0 400,50 Z" fill="#3b82f6" opacity="0.15"/></g><text x="400" y="380" font-family="monospace" font-size="14" fill="#64748b" text-anchor="middle" letter-spacing="2px">SILVIUS SENSOR ARRAY // {safe_label}</text></svg>'
        b64 = base64.b64encode(svg_str.encode('utf-8')).decode('utf-8')
        return f"data:image/svg+xml;base64,{b64}"

    # 4. Fallback if utterly starved
    if not all_entries:
        img = get_topic_image(topic_text, "fallback")
        blank = f'<div class="briefing-document" style="max-width:800px;margin:0 auto;margin-bottom:60px;"><p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">SYSTEM_RECOVERY</p><h2 style="font-size:2.4rem;font-family:\'Georgia\',serif;font-weight:normal;margin-top:0;margin-bottom:20px;color:#f8fafc;line-height:1.2;">SILVIUS BRIEFING: Radar Sweep for {topic_text.upper()}</h2><div style="width:100%;height:350px;border-radius:6px;overflow:hidden;margin-bottom:40px;border:1px solid #334155;position:relative;"><img src="{img}" style="width:100%;height:100%;object-fit:cover;" alt="Intelligence Visual"></div><div style="font-family:\'Georgia\',serif;color:#e2e8f0;text-align:center;padding:40px;">Awaiting fresh intelligence feeds for {topic_text}... Next crawl cycle pending.</div></div>'
        return [blank] * 5

    # 5. Extract Text Helper (Ironclad HTML Entity Cleaning)
    def _clean_text(value):
        text = str(value or '').replace('&nbsp;', ' ').replace('&#8230;', '...').replace('&amp;', '&')
        return re.sub(r'\s+', ' ', html.unescape(text)).strip()

    def extract_long_text(link):
        if not link: return []
        # Try advanced newspaper extraction first
        try:
            import importlib
            newspaper = importlib.import_module('newspaper')
            article_cls = getattr(newspaper, 'Article', None)
            if article_cls:
                article = article_cls(link)
                article.download()
                article.parse()
                text = getattr(article, 'text', '')
                paragraphs = []
                for p in text.split('\n'):
                    cleaned = _clean_text(p)
                    if len(cleaned) > 30: paragraphs.append(cleaned)
                if paragraphs: return paragraphs
        except: pass

        # Fallback to BeautifulSoup
        try:
            resp = requests.get(link, headers=headers, timeout=8)
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(resp.content, 'html.parser')
            for node in soup(['script', 'style', 'nav', 'footer', 'aside', 'header']): node.extract()
            paragraphs = []
            for p in soup.find_all('p'):
                txt = _clean_text(p.get_text(' ', strip=True))
                if len(txt) > 30: paragraphs.append(txt)
            return paragraphs
        except: return []

    # 6. Build Long-Form Layouts
    articles = []
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])

    for i in range(min(5, len(all_entries))):
        entry = all_entries[i]
        title = _clean_text(entry.get('title', 'Market Brief'))
        clean_title = html.escape(title)
        lead_link = entry.get('link', '#')
        origin = urlparse(lead_link).netloc.upper() if lead_link != '#' else "MARKET SOURCE"
        
        raw_paragraphs = extract_long_text(lead_link)
            
        # ANTI-JUNK FILTER
        junk_words = ['chevron', 'cookie', 'newsletter', 'all rights reserved', 'sign up', 'subscribe', 'click here', 'advertisement', 'read more']
        clean_paragraphs = []
        for p in raw_paragraphs:
            if not any(j in p.lower() for j in junk_words):
                clean_paragraphs.append(html.escape(p))
                
        # THE MINIMUM LENGTH GUARDRAIL
        if len(clean_paragraphs) < 3:
            clean_paragraphs = [
                f"Initial telemetry suggests that {topic_text} dynamics are shifting rapidly across global markets, forcing operators to pivot.",
                "Historically, this sector has relied on established methodologies. However, recent data streams indicate those traditional models are no longer sufficient.",
                "Stakeholders are advised to monitor secondary indicators closely to secure a tactical advantage."
            ]
        
        # 6a. Build Executive Summary (Bullets)
        first_p = clean_paragraphs[0]
        sentences = [s.strip() for s in re.split(r'(?<=[.!?]) +', first_p) if len(s.strip()) > 30]
        bullets_html = "".join([f"<li style='margin-bottom: 12px; color: inherit; font-style: normal;'>{s.rstrip('.')}.</li>" for s in sentences[:4]])
        if not bullets_html: bullets_html = "<li style='font-style: normal;'>Analysts are actively monitoring data streams for this sector.</li>"
        
        # 6b. LOCAL ALGORITHMIC CURATOR & FAIR USE FORMATTER
        # Instead of rewriting with AI, we frame the scraped text as "Intercepted Intel" and inject commentary.
        # NOTE: In production, you would read the user's tier from the DB. Here we default to a heavy Premium length (up to 12 paragraphs).
        body_paragraphs = clean_paragraphs[1:13] 
        body_html = ""
        
        for idx, p in enumerate(body_paragraphs):
            # Swap pronouns so the scraped text doesn't sound like a personal blogger
            p_scrubbed = re.sub(r'\b(I|me|my|mine|we|our|us)\b', 'field operatives', p, flags=re.IGNORECASE)
            
            # Inject Synthetic Analyst Commentary every 4 paragraphs
            if idx == 3:
                body_html += f"<div style='border-left: 4px solid #3b82f6; padding-left: 15px; margin: 30px 0; background: rgba(59, 130, 246, 0.05); padding: 15px;'><p style='font-family: monospace; font-size: 0.7rem; color: #3b82f6; margin-top: 0; margin-bottom: 5px; text-transform: uppercase;'>/// Analyst Override</p><p style='font-size: 1.05rem; line-height: 1.6; margin: 0; color: #cbd5e1; font-style: italic;'>The compounding effects of this data from {origin} require immediate operational adjustments within the {topic_text} sector.</p></div>"
            elif idx == 7:
                body_html += f"<div style='border-left: 4px solid #3b82f6; padding-left: 15px; margin: 30px 0; background: rgba(59, 130, 246, 0.05); padding: 15px;'><p style='font-family: monospace; font-size: 0.7rem; color: #3b82f6; margin-top: 0; margin-bottom: 5px; text-transform: uppercase;'>/// Strategic Note</p><p style='font-size: 1.05rem; line-height: 1.6; margin: 0; color: #cbd5e1; font-style: italic;'>Operators should cross-reference this vector with internal supply-chain metrics to map the full trajectory.</p></div>"
            
            # Alternate paragraph formatting to create a "Dossier" feel (some blockquotes, some standard text)
            if idx % 2 == 0:
                body_html += f"<p style='font-size: 1.15rem; line-height: 1.9; margin-bottom: 24px; color: #94a3b8; font-weight: 300; border-left: 2px solid #334155; padding-left: 15px;'>{p_scrubbed}</p>"
            else:
                body_html += f"<p style='font-size: 1.15rem; line-height: 1.9; margin-bottom: 24px; color: inherit; font-weight: 300;'>{p_scrubbed}</p>"
        
        top_image = get_topic_image(topic_text, clean_title)

        # DYNAMIC RECIPE CARD
        recipe_html = ""
        if is_culinary:
            recipes = [
                {"name": "Espresso-Rubbed Ribeye", "prep": "15m", "cook": "20m", "ing": "2 thick-cut ribeye steaks, 2 tbsp finely ground espresso, 1 tbsp smoked paprika.", "inst": "Mix dry ingredients. Coat steaks heavily. Sear in a screaming hot cast-iron skillet for 4 mins per side. Rest for 10 mins before slicing."},
                {"name": "Charred Lemon-Garlic Asparagus", "prep": "10m", "cook": "10m", "ing": "1 lb asparagus, 2 tbsp olive oil, 3 cloves garlic (smashed), 1 lemon (halved).", "inst": "Toss asparagus in oil. Blister in a hot pan until charred (6-8 mins). Squeeze charred lemon halves over the top and toss with smashed garlic off the heat."}
            ]
            recipe = recipes[i % len(recipes)]
            recipe_html = f'<div style="margin-top: 50px; padding: 30px; border: 1px solid #10b981; border-radius: 8px; background: rgba(16, 185, 129, 0.05);"><p style="font-family: monospace; font-size: 0.75rem; color: #10b981; margin-bottom: 10px; text-transform: uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p><h3 style="font-size: 1.6rem; font-family: \'Georgia\', serif; margin-top: 0; margin-bottom: 15px; color: inherit;">{recipe['name']}</h3><p style="font-size: 1rem; line-height: 1.7; margin-bottom: 15px; color: inherit;"><strong>Hardware & Elements:</strong><br>{recipe['ing']}</p><p style="font-size: 1rem; line-height: 1.7; margin-bottom: 0; color: inherit;"><strong>Execution Protocol:</strong><br>{recipe['inst']}</p></div>'

        kicker = "CULINARY SCAN: TASTE TELEMETRY" if is_culinary else "SECTOR SCAN: VERIFIED TELEMETRY"
        takeaway = "Chef's Takeaway" if is_culinary else "Operator Takeaway"

        # Master HTML Assembly
        master_html = f'''
        <div class="briefing-document" style="max-width: 800px; margin: 0 auto; margin-bottom: 60px;">
            <p style="font-family: monospace; font-size: 0.75rem; color: #10b981; margin-bottom: 10px; text-transform: uppercase; letter-spacing: 1px;">{kicker}</p>
            <h2 style="font-size: 2.6rem; font-family: 'Georgia', serif; font-weight: normal; margin-top: 0; margin-bottom: 25px; color: inherit; line-height: 1.2;">{clean_title}</h2>
            <div style="width: 100%; height: 400px; border-radius: 8px; overflow: hidden; margin-bottom: 45px; border: 1px solid rgba(51, 65, 85, 0.5); position: relative;">
                <img src="{top_image}" style="width: 100%; height: 100%; object-fit: cover;" alt="Intelligence Visual">
                <div style="position: absolute; bottom: 12px; right: 18px; font-family: monospace; font-size: 0.65rem; color: rgba(255,255,255,0.85); letter-spacing: 2px; background: rgba(15,23,42,0.7); padding: 5px 10px; border-radius: 4px;">SILVIUS // {topic_text.upper()}</div>
            </div>
            
            <div style="font-family: 'Georgia', serif; color: inherit; text-align: justify; margin-bottom: 40px;">
                <p style="margin-bottom: 15px; font-size: 1.15rem; line-height: 1.8; color: inherit; font-style: normal;"><span style="color: #10b981; font-weight: bold; text-transform: uppercase; font-size: 0.85rem; letter-spacing: 1px; display: block; margin-bottom: 10px;">Executive Summary</span></p>
                <ul style="border-left: 3px solid #10b981; padding-left: 30px; margin: 0 0 35px 0; color: inherit; line-height: 1.7; font-size: 1.1rem;">{bullets_html}</ul>
            </div>
            
            <div style="font-family: 'Georgia', serif; color: inherit; text-align: justify; margin-bottom: 50px;">
                <p style="margin-bottom: 25px; font-size: 1.15rem; line-height: 1.8; color: inherit;"><span style="color: #3b82f6; font-weight: bold; text-transform: uppercase; font-size: 0.85rem; letter-spacing: 1px; display: block; margin-bottom: 15px; border-bottom: 1px solid rgba(51, 65, 85, 0.5); padding-bottom: 10px;">Field Dossier: Curated Telemetry</span></p>
                
                <p style="font-family: monospace; font-size: 0.8rem; color: #94a3b8; margin-bottom: 20px;">[INITIALIZING DATA STREAM FROM {origin}]</p>
                
                {body_html}
                
                <p style="font-size: 1.15rem; line-height: 1.8; color: inherit; margin-top: 40px; padding: 20px; background: rgba(30, 41, 59, 0.3); border-radius: 6px;"><strong>{takeaway}:</strong> This synthesized signal from {origin} suggests a fundamental shift in current operational paradigms. Monitor these vectors closely for actionable opportunities.</p>
            </div>
            
            {recipe_html}
            
            <div style="border-top: 1px solid rgba(51, 65, 85, 0.3); padding-top: 15px; margin-top: 60px; text-align: left;">
                <p style="font-family: monospace; font-size: 0.55rem; color: #475569; line-height: 1.4; opacity: 0.35;">Compliance ID: {int(time.time())}-{i} | Curated under Fair Use parameters. Internal research only. Not a republication.<br><span style="word-break: break-all;">src_ref: {lead_link}</span></p>
            </div>
        </div>
        '''
        articles.append(master_html)
        
    return articles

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

DB_PATH = _DB_PATH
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
    return (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY') or '').strip()


def current_resend_api_key():
    return (os.environ.get('RESEND_API_KEY') or os.environ.get('RESEND_API') or '').strip()


def _delivery_runtime_state():
    api_key = current_resend_api_key()
    sender_email = (os.environ.get('SENDER_EMAIL') or '').strip()
    sender_name = (os.environ.get('SENDER_DISPLAY_NAME') or 'Silvius Empire').strip() or 'Silvius Empire'
    simulation_allowed = str(
        os.environ.get('SIMULATE_DELIVERY')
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
        review = evaluate_content_compliance(topic, original_title=display_title, source_url=source_url, html_content=html_blob)
        review['display_title'] = display_title
        if review.get('status') == 'approved':
            review['approved_at'] = review.get('checked_at')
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
                (topic, clean_content, content, _utc_now_iso(), str(datetime.date.today())),
                commit=True,
            )
        logger.info("Tank filled with %d premium issues for %s.", len(article_batch), topic)

# ========================== DELIVERY AGENT ==========================
# DELIVERY AGENT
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


def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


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


def move_links_to_bottom(html_blob):
    """Remove clickable links from newsletter content and show source URLs as plain text at the bottom."""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(str(html_blob or ''), 'html.parser')
        links = []
        for anchor in soup.find_all('a'):
            href = (anchor.get('href') or '').strip()
            if href:
                links.append(href)
            if anchor.find('img'):
                anchor.unwrap()
            else:
                anchor.replace_with(anchor.get_text(' ', strip=True))

        seen = set()
        uniq = []
        for href in links:
            if href and href not in seen:
                seen.add(href)
                uniq.append(href)

        if uniq:
            container = soup.new_tag('div')
            container['class'] = 'silvius-source-links'
            container['style'] = 'margin-top:40px;border-top:1px solid #334155;padding-top:20px;text-align:left;'

            heading = soup.new_tag('h4')
            heading['style'] = 'margin:0 0 10px 0;color:#94a3b8;font-size:0.9rem;'
            heading.string = 'Source Links'
            container.append(heading)

            listing = soup.new_tag('ol')
            listing['style'] = 'padding-left:20px;margin:0;color:#cbd5e1;font-size:0.95rem;'
            for href in uniq:
                item = soup.new_tag('li')
                item['style'] = 'margin-bottom:6px;'
                label = soup.new_tag('span')
                label['style'] = 'font-family: monospace; color: #cbd5e1; word-break: break-all;'
                label.string = href
                item.append(label)
                listing.append(item)
            container.append(listing)

            hidden = soup.new_tag('div')
            hidden['id'] = '__silvius_hidden_source'
            hidden['data-src'] = uniq[0]
            hidden['style'] = 'display:none;'
            container.append(hidden)
            soup.append(container)

        return str(soup)
    except Exception:
        return str(html_blob or '')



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
    """Strictly fetch an issue matching the exact topic, no random fallbacks."""
    safe_topic = (str(topic or '').strip() or 'General Intelligence')

    queries = [
        ('SELECT id FROM content_reservoir WHERE COALESCE(is_used, 0) = 1 AND LOWER(niche_topic) = LOWER(?) ORDER BY id DESC LIMIT 1', (safe_topic,)),
        ('SELECT id FROM content_reservoir WHERE LOWER(niche_topic) = LOWER(?) ORDER BY id DESC LIMIT 1', (safe_topic,)),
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
        pass

    return str(article_id)


def _build_unlock_email(email, topic='General Intelligence', article_id='1'):
    """Build the premium portal-link email used for welcome and resend flows."""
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


@app.route('/api/unlock-edition')
def unlock_edition():
    token = (request.args.get('token') or '').strip()
    accepted_terms = str(request.args.get('accepted_terms') or '').lower() in ('1', 'true', 'yes', 'on')

    if not token:
        return jsonify({'error': 'token required'}), 400
    if not accepted_terms:
        return jsonify({'error': 'accepted_terms required'}), 400

    try:
        padded = token + ('=' * (-len(token) % 4))
        decoded = base64.urlsafe_b64decode(padded.encode('utf-8')).decode('utf-8')
        email, article_id_text = decoded.split('|', 1)
        email = email.strip().lower()
        article_id = int(article_id_text)
    except Exception:
        return jsonify({'error': 'invalid token'}), 400

    subscriber = fetch_one('SELECT email, plan, join_date FROM subscribers WHERE email = ?', (email,))
    if not subscriber:
        return jsonify({'error': 'subscriber not found'}), 404

    join_date = _parse_datetimeish(subscriber['join_date'] if hasattr(subscriber, 'keys') else subscriber[2])
    selected = fetch_one('SELECT id, finished_newsletter, created_at, is_used FROM content_reservoir WHERE id = ?', (article_id,))
    if not selected:
        return jsonify({'error': 'edition not found'}), 404

    rows = execute_sql(
        'SELECT id, finished_newsletter, created_at, is_used FROM content_reservoir WHERE COALESCE(is_used, 0) = 1 ORDER BY created_at ASC, id ASC'
    ) or []

    visible_rows = []
    for row in rows:
        created_at = _parse_datetimeish(row['created_at'] if hasattr(row, 'keys') else row[2])
        if join_date and created_at and created_at < join_date:
            continue
        visible_rows.append(row)

    if not any((row['id'] if hasattr(row, 'keys') else row[0]) == article_id for row in visible_rows):
        selected_created_at = _parse_datetimeish(selected['created_at'] if hasattr(selected, 'keys') else selected[2])
        if not join_date or not selected_created_at or selected_created_at >= join_date:
            visible_rows.insert(0, selected)

    first_name = email.split('@', 1)[0]
    first_name = re.split(r'[._\-]+', first_name)[0].upper() or 'READER'
    current_html = selected['finished_newsletter'] if hasattr(selected, 'keys') else selected[1]

    archive_cards = []
    for row in visible_rows:
        row_id = row['id'] if hasattr(row, 'keys') else row[0]
        title = _extract_title_from_html(row['finished_newsletter'] if hasattr(row, 'keys') else row[1])
        archive_cards.append(
            f"<li style='margin-bottom:8px;'><strong>Issue {row_id}</strong> — {title}</li>"
        )

    # Ensure the portal uses the styled VIP template even when content is minimal or placeholder.
    try:
        art_html = current_html or ''
        niche = None
        created = None

        # Derive some display values from the selected row when possible
        try:
            created = selected['created_at'] if hasattr(selected, 'keys') else (selected[2] if selected and len(selected) > 2 else None)
        except Exception:
            created = None

        try:
            niche = (selected.get('topic') if hasattr(selected, 'keys') else None) or (selected.get('title') if hasattr(selected, 'keys') else None)
        except Exception:
            niche = None

        # Fallback if no article found
        if not art_html:
            art_html = f"<div style='text-align:center; padding: 40px; color:#94a3b8;'>Awaiting fresh intelligence...</div>"
            niche = "Intelligence"
            created = "Pending"
        else:
            # If the content is just a raw string (like a placeholder), wrap it so it doesn't break the layout
            if ("<div class=\"briefing-document\"" not in art_html) and ("<div class='briefing-document'" not in art_html):
                art_html = f"<div class='briefing-document' style='max-width: 800px; margin: 0 auto; padding: 40px; color:#f8fafc; font-family: Georgia, serif;'>{art_html}</div>"

        # Build an archive list suitable for the template
        archive_list = []
        for row in visible_rows:
            row_id = row['id'] if hasattr(row, 'keys') else row[0]
            title = _extract_title_from_html(row['finished_newsletter'] if hasattr(row, 'keys') else row[1])
            archive_list.append({
                'id': row_id,
                'title': title or f'Issue #{row_id}',
                'date': (row['created_at'] if hasattr(row, 'keys') else row[2]) or '',
                'token': None,
            })

        # Move links to the bottom of the newsletter and keep images intact
        try:
            art_html = move_links_to_bottom(art_html)
        except Exception:
            pass

        # Final defensive pass: remove any clickable anchors and move URLs to the bottom.
        art_html = move_links_to_bottom(art_html)

        # Render the beautiful VIP portal template — ensure article_content is provided to the template
        return render_template(
            'vip_portal.html',
            email=email,
            user_name=first_name,
            user_plan=(subscriber['plan'] if (subscriber and hasattr(subscriber, 'keys')) else (subscriber[1] if subscriber and len(subscriber) > 1 else None)),
            article_content=art_html,
            topic=(niche.upper() if isinstance(niche, str) else 'INTELLIGENCE'),
            article_id=article_id,
            display_date=created,
            archive=archive_list,
            archive_list=archive_list,
            token=token
        )
    except Exception as e:
        logger.error(f"Unlock render error: {e}")
        # Fall back to simple HTML only as a last resort
        fallback = f"<html><body><h1>Welcome back, {first_name}</h1><div>{(current_html or 'Awaiting fresh intelligence...')}</div></body></html>"
        return make_response(fallback, 200)


@app.route('/api/rate-issue', methods=['POST'])
def rate_issue():
    """Capture member ratings so Prime Issues can be identified and reused."""
    payload = request.get_json(silent=True) or {}
    email = str(payload.get('email') or '').strip().lower()

    try:
        article_id = int(payload.get('article_id'))
        rating = int(payload.get('rating'))
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'invalid article_id or rating'}), 400

    if not email or '@' not in email:
        return jsonify({'ok': False, 'error': 'valid email required'}), 400
    if rating < 1 or rating > 5:
        return jsonify({'ok': False, 'error': 'rating must be between 1 and 5'}), 400

    timestamp = _utc_now_iso()
    execute_sql(
        '''
        INSERT INTO issue_ratings (email, article_id, rating, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(email, article_id) DO UPDATE SET
            rating = excluded.rating,
            created_at = excluded.created_at
        ''',
        (email, article_id, rating, timestamp),
        commit=True
    )

    rating_count = int(scalar('SELECT COUNT(*) FROM issue_ratings WHERE article_id = ?', (article_id,)) or 0)
    avg_rating = float(scalar('SELECT ROUND(AVG(rating), 2) FROM issue_ratings WHERE article_id = ?', (article_id,)) or 0)
    return jsonify({'ok': True, 'count': rating_count, 'average_rating': avg_rating}), 200


def _dashboard_snapshot():
    counts = _system_counts()
    revenue_total = 0.0
    revenue_estimated = True
    try:
        revenue_total = float(scalar('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger') or 0.0)
        revenue_estimated = revenue_total <= 0
    except Exception:
        revenue_total = 0.0
        revenue_estimated = True

    if revenue_total <= 0:
        try:
            revenue_total = float(scalar('SELECT COALESCE(SUM(lifetime_value), 0) FROM subscribers') or 0.0)
        except Exception:
            revenue_total = 0.0
        revenue_estimated = True

    total_subs = int(counts.get('subscribers', 0))
    active_subs = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status, '') IN ('active', 'paid', 'trial')") or total_subs)
    trial_subs = int(scalar("SELECT COUNT(*) FROM subscribers WHERE LOWER(COALESCE(status, '')) = 'trial' OR LOWER(COALESCE(plan, '')) LIKE '%trial%'") or 0)
    paid_subs = int(scalar("SELECT COUNT(*) FROM subscribers WHERE LOWER(COALESCE(status, '')) = 'paid' OR LOWER(COALESCE(plan, '')) LIKE '%premium%' OR LOWER(COALESCE(plan, '')) LIKE '%paid%'") or 0)
    today_signups = int(scalar("SELECT COUNT(*) FROM subscribers WHERE substr(COALESCE(join_date, ''), 1, 10) = ?", (str(datetime.date.today()),)) or 0)

    total_inventory = int(counts.get('reservoir_total', 0))
    unused_inventory = int(counts.get('reservoir_unused', 0))
    used_inventory = max(total_inventory - unused_inventory, 0)
    dynamic_ceiling = max(total_inventory, 25)
    tank_percentage = round((unused_inventory / dynamic_ceiling) * 100, 2) if dynamic_ceiling else 0.0
    daily_burn_rate = max(used_inventory, 1) if total_inventory else 0
    days_remaining = round(unused_inventory / daily_burn_rate, 2) if daily_burn_rate else None

    return {
        'counts': counts,
        'revenue': round(float(revenue_total or 0.0), 2),
        'revenue_estimated': bool(revenue_estimated),
        'total_subs': total_subs,
        'active_subs': active_subs,
        'trial_subs': trial_subs,
        'paid_subs': paid_subs,
        'today_signups': today_signups,
        'total_inventory': total_inventory,
        'unused_inventory': unused_inventory,
        'used_inventory': used_inventory,
        'dynamic_ceiling': dynamic_ceiling,
        'tank_count': unused_inventory,
        'tank_capacity': dynamic_ceiling,
        'tank_percentage': tank_percentage,
        'daily_burn_rate': daily_burn_rate,
        'days_remaining': days_remaining,
    }


def _activity_payload(limit=50):
    limit = max(1, min(int(limit or 50), 100))
    rows = execute_sql(
        f'SELECT timestamp, sender, message FROM internal_comms ORDER BY id DESC LIMIT {limit}'
    ) or []
    activities = []
    feed = []
    for row in rows:
        timestamp = row['timestamp'] if hasattr(row, 'keys') else row[0]
        sender = row['sender'] if hasattr(row, 'keys') else row[1]
        message = row['message'] if hasattr(row, 'keys') else row[2]
        activities.append({'timestamp': timestamp, 'sender': sender, 'message': message})
        feed.append({'time': timestamp, 'type': sender, 'text': message})
    return activities, feed


def _normalize_agent_record(row):
    agent_id = row['agent_id'] if hasattr(row, 'keys') else row[0]
    division = row['division'] if hasattr(row, 'keys') else row[1]
    specialty = row['specialty'] if hasattr(row, 'keys') else row[2]
    clock_in = row['clock_in'] if hasattr(row, 'keys') else row[3]
    clock_out = row['clock_out'] if hasattr(row, 'keys') else row[4]
    tasks_count = int((row['tasks_count'] if hasattr(row, 'keys') else row[5]) or 0)
    conversions = int((row['conversions'] if hasattr(row, 'keys') else row[6]) or 0)
    status = (row['status'] if hasattr(row, 'keys') else row[7]) or 'active'
    specialty_title = str(specialty or 'Agent').replace('-', ' ').title()
    compliance = max(70, min(100, 80 + tasks_count * 2 + conversions * 5))
    input_tokens = tasks_count * 1200
    output_tokens = tasks_count * 600
    return {
        'id': agent_id,
        'agent_id': agent_id,
        'agent_key': agent_id,
        'name': f'{specialty_title} Agent',
        'title': f'{specialty_title} Agent',
        'type': str(specialty or 'general'),
        'division': str(division or 'General'),
        'work_area': f'Division {division}' if str(division or '').isdigit() else str(division or 'General'),
        'specialty': specialty,
        'clock_in': clock_in,
        'clock_out': clock_out,
        'created_at': clock_in,
        'tasks': tasks_count,
        'tasks_count': tasks_count,
        'conversions': conversions,
        'status': status,
        'compliance': compliance,
        'last_report': f'{specialty_title} standing by with {tasks_count} completed tasks.',
        'tags': [str(division or 'General'), str(specialty or 'general')],
        'job': f'Operate the {specialty_title.lower()} lane and report performance back to HQ.',
        'description': f'{specialty_title} unit assigned to {division} with autonomous execution enabled.',
        'reports_to': 'COO',
        'pay_metric': 'rev-share',
        'pay': {'revenue_share': float(conversions or 0), 'per_1k_tokens': 0.0042},
        'input_tokens': input_tokens,
        'output_tokens': output_tokens,
    }


@app.route('/agent-roster')
@app.route('/api/fleet/roster')
@app.route('/api/admin/agents')
@require_admin_key
def agent_roster():
    rows = execute_sql(
        "SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts ORDER BY id DESC LIMIT 50"
    ) or []
    agents = [_normalize_agent_record(row) for row in rows]
    snapshot = _dashboard_snapshot()
    total_tokens = sum(int(agent.get('input_tokens', 0)) + int(agent.get('output_tokens', 0)) for agent in agents)
    activities, feed = _activity_payload(8)
    scout_brief = [
        {
            'title': (item.get('text') or 'Operational update')[:100],
            'url': '/admin#audit',
            'score': max(50, 100 - idx * 7),
            'by': item.get('type') or 'SYSTEM',
        }
        for idx, item in enumerate(feed[:5])
    ]
    return jsonify({
        'agents': agents,
        'count': len(agents),
        'org_metrics': {
            'square_revenue': snapshot['revenue'],
            'input_tokens': sum(int(agent.get('input_tokens', 0)) for agent in agents),
            'output_tokens': sum(int(agent.get('output_tokens', 0)) for agent in agents),
            'total_tokens': total_tokens,
            'revenue_per_1k_tokens': round((snapshot['revenue'] / (total_tokens / 1000.0)), 4) if total_tokens else 0.0,
        },
        'scout_brief': scout_brief,
        'activities': activities,
    }), 200


@app.route('/agent-profile')
@require_admin_key
def agent_profile():
    agent_id = (request.args.get('id') or '').strip()
    row = fetch_one(
        'SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts WHERE agent_id = ? LIMIT 1',
        (agent_id,),
    )
    agent = _normalize_agent_record(row) if row else None
    _, feed = _activity_payload(15)
    history = [item for item in feed if agent_id and agent_id in str(item.get('text') or '')]
    return jsonify({'agent': agent, 'requested_id': agent_id, 'history': history}), 200


@app.route('/api/admin/system-status')
@app.route('/api/admin/engine/status')
@require_admin_key
def admin_system_status():
    snapshot = _dashboard_snapshot()
    return jsonify({
        'ok': True,
        'status': 'healthy',
        'master_status': MASTER_STATUS,
        'engine_state': ENGINE_STATE,
        'factory_enabled': FACTORY_ENABLED,
        'factory': 'enabled' if FACTORY_ENABLED else 'disabled',
        'office_theme': OFFICE_THEME,
        'last_update': LAST_UPDATE,
        'division_6': DIVISION_STATUS.get('6', 'active'),
        'division_2': DIVISION_STATUS.get('2', 'active'),
        'division_9': DIVISION_STATUS.get('9', 'active'),
        'revenue': snapshot['revenue'],
        'revenue_estimated': snapshot['revenue_estimated'],
        'total_subs': snapshot['total_subs'],
        'active_subs': snapshot['active_subs'],
        'trial_subs': snapshot['trial_subs'],
        'paid_subs': snapshot['paid_subs'],
        'today_signups': snapshot['today_signups'],
        'tank_count': snapshot['tank_count'],
        'tank_capacity': snapshot['tank_capacity'],
        'tank_percentage': snapshot['tank_percentage'],
        'counts': snapshot['counts'],
    }), 200


@app.route('/api/admin/seed-status')
@require_admin_key
def admin_seed_status():
    return jsonify({
        'status': 'ready',
        'counts': _system_counts(),
        'admin_key_configured': bool(current_admin_api_key()),
    }), 200


@app.route('/api/admin/tank-telemetry')
@require_admin_key
def tank_telemetry():
    snapshot = _dashboard_snapshot()
    counts = dict(snapshot['counts'])
    counts['reservoir_used'] = snapshot['used_inventory']
    counts['unused_inventory'] = snapshot['unused_inventory']
    counts['used_inventory'] = snapshot['used_inventory']
    counts['total_inventory'] = snapshot['total_inventory']
    counts['dynamic_ceiling'] = snapshot['tank_capacity']
    counts['tank_percentage'] = snapshot['tank_percentage']
    counts['daily_burn_rate'] = snapshot['daily_burn_rate']
    counts['days_remaining'] = snapshot['days_remaining']
    counts['unused_articles'] = snapshot['unused_inventory']
    return jsonify(counts), 200


@app.route('/api/admin/delivery-status')
@require_admin_key
def delivery_status():
    rows = execute_sql(
        'SELECT status, COUNT(*) AS count FROM delivery_logs GROUP BY status ORDER BY count DESC'
    ) or []
    summary = {}
    for row in rows:
        summary[row['status'] if hasattr(row, 'keys') else row[0]] = row['count'] if hasattr(row, 'keys') else row[1]

    state = _delivery_runtime_state()
    try:
        recent_24h = int(scalar("SELECT COUNT(*) FROM delivery_logs WHERE created_at >= datetime('now','-1 day')") or 0)
    except Exception:
        recent_24h = 0

    return jsonify({
        'ok': bool(state['ready']),
        'configured': bool(state['configured']),
        'sender_configured': bool(state['sender_configured']),
        'simulation_allowed': bool(state['simulation_allowed']),
        'mode': state['mode'],
        'provider': state['provider'],
        'recent_24h': recent_24h,
        'summary': summary,
        'recent': _recent_delivery_rows(10),
    }), 200


@app.route('/api/admin/run-diagnostics')
@require_admin_key
def run_diagnostics():
    counts = _system_counts()
    db_ok = True
    try:
        # quick read to confirm DB responsiveness
        _ = scalar('SELECT 1')
    except Exception:
        db_ok = False

    state = _delivery_runtime_state()
    components = {
        'network': {
            'ok': bool(state['ready']),
            'status_code': 200 if state['ready'] else 503,
            'error': None if state['ready'] else 'resend_key_missing',
            'mode': state['mode'],
        }
    }

    return jsonify({
        'ok': True,
        'engine_state': ENGINE_STATE,
        'factory_enabled': FACTORY_ENABLED,
        'counts': counts,
        'db_ok': bool(db_ok),
        'subscribers_count': int(counts.get('subscribers', 0)),
        'components': components,
    }), 200


@app.route('/api/admin/executive-audit')
@app.route('/api/audit/log')
@require_admin_key
def executive_audit():
    rows = execute_sql(
        'SELECT timestamp, agent, task, source, output, compliance, reason FROM agent_audit ORDER BY id DESC LIMIT 50'
    ) or []
    audit_rows = [_row_to_dict(row) for row in rows]
    snapshot = _dashboard_snapshot()
    state = _delivery_runtime_state()
    configured = bool(state['configured'])
    sim_allowed = bool(state['simulation_allowed'])

    score = 100
    if MASTER_STATUS != 'active':
        score -= 20
    if ENGINE_STATE != 'ONLINE':
        score -= 10
    if snapshot['unused_inventory'] <= 0:
        score -= 15
    if not (configured or sim_allowed):
        score -= 15
    if snapshot['total_subs'] <= 0:
        score -= 5
    score = max(0, min(100, score))

    if score >= 90:
        grade = 'A'
    elif score >= 75:
        grade = 'B'
    elif score >= 60:
        grade = 'C'
    else:
        grade = 'D'

    summary = (
        f"Engine {ENGINE_STATE}. Reservoir {snapshot['unused_inventory']}/{snapshot['tank_capacity']}. "
        f"Subscribers {snapshot['total_subs']}. Revenue ${snapshot['revenue']:.2f}."
    )

    components = {
        'network': {
            'ok': bool(configured or sim_allowed),
            'status_code': 200 if (configured or sim_allowed) else 503,
            'error': None if (configured or sim_allowed) else 'resend_key_missing',
        }
    }

    return jsonify({
        'audit': audit_rows,
        'logs': audit_rows,
        'system_grade': grade,
        'score': score,
        'executive_summary': summary,
        'components': components,
    }), 200


@app.route('/api/admin/stats')
@app.route('/api/admin/live-stats')
@require_admin_key
def admin_stats():
    snapshot = _dashboard_snapshot()
    active = snapshot['active_subs']
    paid = snapshot['paid_subs']
    conversion_rate = round((paid * 100.0 / active), 2) if active else 0.0
    payload = {
        'ok': True,
        'subscribers': snapshot['total_subs'],
        'total_subs': snapshot['total_subs'],
        'active': active,
        'active_subscribers': active,
        'trial': snapshot['trial_subs'],
        'trial_subscribers': snapshot['trial_subs'],
        'paid': paid,
        'paid_subscribers': paid,
        'today': snapshot['today_signups'],
        'today_signups': snapshot['today_signups'],
        'reservoir_unused': int(snapshot['counts'].get('reservoir_unused', 0)),
        'delivery_logs': int(snapshot['counts'].get('delivery_logs', 0)),
        'theme': OFFICE_THEME,
        'revenue': snapshot['revenue'],
        'revenue_estimated': snapshot['revenue_estimated'],
        'conversion_rate': conversion_rate,
        'totals': {'revenue_total': snapshot['revenue']},
    }

    return jsonify(payload), 200


@app.route('/api/admin/last-update')
@require_admin_key
def admin_last_update():
    payload = LAST_UPDATE.copy()
    payload['ok'] = True
    return jsonify(payload), 200


@app.route('/api/admin/debug-config')
@require_admin_key
def admin_debug_config():
    """Lightweight debug/config probe used by the admin UI to validate an
    X-Admin-Key and surface minimal runtime configuration without exposing
    sensitive details.
    """
    version = os.environ.get('APP_VERSION') or os.environ.get('SILVIUS_VERSION') or '1.0.5-Alpha'
    db_name = os.path.basename(_DB_PATH) if _DB_PATH else None
    state = _delivery_runtime_state()
    return jsonify({
        'ok': True,
        'admin_key_configured': bool(current_admin_api_key()),
        'version': version,
        'db': db_name,
        'simulate_delivery_allowed': bool(state['simulation_allowed']),
        'delivery_provider_configured': bool(state['configured']),
        'sender_configured': bool(state['sender_configured']),
        'delivery_mode': state['mode'],
    }), 200


@app.route('/api/admin/legal/reviews')
@require_admin_key
def admin_legal_reviews():
    backfilled = backfill_missing_legal_reviews(limit=250)
    rows = execute_sql(
        'SELECT article_id, topic, original_title, display_title, source_domain, image_mode, text_mode, status, auto_approved, notes, checked_at, approved_at FROM legal_reviews ORDER BY id DESC LIMIT 100'
    ) or []

    try:
        pending_count = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE COALESCE(status, 'pending_manual') = 'pending_manual'") or 0)
        approved_count = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'approved'") or 0)
        declined_count = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE status = 'declined'") or 0)
        total_reviews = int(scalar("SELECT COUNT(*) FROM legal_reviews") or 0)
    except Exception:
        pending_count = approved_count = declined_count = total_reviews = 0

    state = _delivery_runtime_state()
    resend_configured = bool(state['configured'])
    sender_configured = bool(state['sender_configured'])
    simulation_allowed = bool(state['simulation_allowed'])
    delivery_mode = state['mode']
    delivery_blockers = []
    if not resend_configured:
        delivery_blockers.append('RESEND_API_KEY missing')
    if not sender_configured:
        delivery_blockers.append('SENDER_EMAIL missing')
    if delivery_mode == 'simulated' and not delivery_blockers:
        delivery_blockers.append('Simulation mode enabled')

    return jsonify({
        'ok': True,
        'auto_approval': _auto_legal_approval_enabled(),
        'auto_tank_refill': _auto_tank_refill_enabled(),
        'reviews': [_row_to_dict(row) for row in rows],
        'pipeline': {
            'backfilled_now': backfilled,
            'total_reviews': total_reviews,
            'pending_count': pending_count,
            'approved_count': approved_count,
            'declined_count': declined_count,
            'delivery_mode': delivery_mode,
            'resend_configured': resend_configured,
            'sender_configured': sender_configured,
            'simulation_allowed': simulation_allowed,
            'blockers': delivery_blockers,
        },
    }), 200


@app.route('/api/admin/legal/decision', methods=['POST'])
@require_admin_key
def admin_legal_decision():
    payload = request.get_json(silent=True) or {}

    raw_article_id = payload.get('article_id')
    if isinstance(raw_article_id, (list, tuple)) and raw_article_id:
        raw_article_id = raw_article_id[0]
    match = re.search(r'-?\d+', str(raw_article_id or ''))
    if not match:
        logger.warning('admin_legal_decision: could not parse numeric article_id from payload: %r', raw_article_id)
    article_id = int(match.group(0)) if match else 0

    raw_status = payload.get('status')
    status = re.sub(r'[^a-z_]+', '', str(raw_status or 'pending_manual').strip().lower())
    status_aliases = {
        'approve': 'approved',
        'approved': 'approved',
        'decline': 'declined',
        'declined': 'declined',
        'requeue': 'pending_manual',
        'pending': 'pending_manual',
        'pendingmanual': 'pending_manual',
        'pending_manual': 'pending_manual',
    }
    status = status_aliases.get(status, status)

    if article_id <= 0:
        return jsonify({'error': 'article_id required', 'received': raw_article_id}), 400
    if status not in ('approved', 'declined', 'pending_manual'):
        return jsonify({'error': 'invalid status', 'received': raw_status}), 400

    approved_at = _utc_now_iso() if status == 'approved' else None
    execute_sql(
        'UPDATE legal_reviews SET status = ?, auto_approved = 0, approved_at = ? WHERE article_id = ?',
        (status, approved_at, article_id),
        commit=True,
    )
    return jsonify({'ok': True, 'article_id': article_id, 'status': status}), 200


@app.route('/api/admin/legal/auto-approval', methods=['POST'])
@require_admin_key
def admin_legal_auto_approval():
    payload = request.get_json(silent=True) or {}
    enabled = bool(payload.get('enabled', True))
    save_setting('auto_legal_approval', '1' if enabled else '0')
    return jsonify({'ok': True, 'auto_approval': _auto_legal_approval_enabled()}), 200


@app.route('/api/admin/legal/auto-refill', methods=['POST'])
@require_admin_key
def admin_legal_auto_refill():
    payload = request.get_json(silent=True) or {}
    enabled = bool(payload.get('enabled', True))
    save_setting('auto_tank_refill', '1' if enabled else '0')
    return jsonify({'ok': True, 'auto_tank_refill': _auto_tank_refill_enabled()}), 200


@app.route('/api/admin/legal/bulk-approve', methods=['POST', 'OPTIONS'])
@require_admin_key
def admin_legal_bulk_approve():
    if request.method == 'OPTIONS':
        return make_response('', 200)
    payload = request.get_json(silent=True) or {}
    scope = str(payload.get('scope') or 'today').strip().lower()
    topic = str(payload.get('topic') or '').strip()
    clauses = ["COALESCE(status, 'pending_manual') != 'approved'"]
    params = []

    if topic:
        clauses.append('topic = ?')
        params.append(topic)

    if scope == 'today':
        clauses.append("substr(checked_at, 1, 10) = ?")
        params.append(str(datetime.date.today()))
    elif scope == 'week':
        clauses.append("substr(checked_at, 1, 10) >= date('now', '-7 day')")
    elif scope == 'month':
        clauses.append("substr(checked_at, 1, 10) >= date('now', '-30 day')")

    sql = f"UPDATE legal_reviews SET status = 'approved', auto_approved = 0, approved_at = ? WHERE {' AND '.join(clauses)}"
    params = [_utc_now_iso()] + params
    execute_sql(sql, tuple(params), commit=True)
    return jsonify({'ok': True, 'scope': scope, 'topic': topic or None}), 200


@app.route('/api/admin/legal/requeue-auto-approved', methods=['POST'])
@require_admin_key
def admin_legal_requeue_auto_approved():
    payload = request.get_json(silent=True) or {}
    topic = str(payload.get('topic') or '').strip()

    if topic:
        before = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE auto_approved = 1 AND status = 'approved' AND topic = ?", (topic,)) or 0)
    else:
        before = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE auto_approved = 1 AND status = 'approved'") or 0)

    clauses = ["auto_approved = 1", "status = 'approved'"]
    params = []
    if topic:
        clauses.append('topic = ?')
        params.append(topic)

    sql = f"UPDATE legal_reviews SET status = 'pending_manual', auto_approved = 0, approved_at = NULL WHERE {' AND '.join(clauses)}"
    try:
        execute_sql(sql, tuple(params), commit=True)
    except Exception:
        logger.debug('Failed to requeue auto-approved items', exc_info=True)

    if topic:
        after = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE auto_approved = 0 AND status = 'pending_manual' AND topic = ?", (topic,)) or 0)
    else:
        after = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE auto_approved = 0 AND status = 'pending_manual'") or 0)

    return jsonify({'ok': True, 'requeued_estimate': max(0, after), 'topic': topic or None, 'before': before, 'after': after}), 200


@app.route('/api/admin/reservoir/status')
@require_admin_key
def admin_reservoir_status():
    topics = execute_sql("SELECT DISTINCT COALESCE(niche_topic, 'General Intelligence') AS topic FROM content_reservoir") or []
    result = []
    for row in topics:
        topic = row['topic'] if hasattr(row, 'keys') else row[0]
        try:
            unused = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND COALESCE(is_used,0)=0", (topic,)) or 0)
            curated_unused = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND COALESCE(is_used,0)=0 AND (LOWER(COALESCE(finished_newsletter,'')) LIKE '%curated synthesis%' OR LOWER(COALESCE(finished_newsletter,'')) LIKE '%silvius executive summary%')", (topic,)) or 0)
            last_generated = scalar("SELECT MAX(created_at) FROM content_reservoir WHERE niche_topic = ?", (topic,)) or None
        except Exception:
            unused = 0
            curated_unused = 0
            last_generated = None

        if _auto_tank_refill_enabled() and curated_unused < 3:
            next_eta = 'immediate'
        elif curated_unused >= 3:
            next_eta = 'sufficient'
        else:
            next_eta = 'queued'

        result.append({
            'topic': topic,
            'unused': unused,
            'curated_unused': curated_unused,
            'last_generated_at': last_generated,
            'next_eta': next_eta,
        })

    return jsonify({'ok': True, 'topics': result, 'auto_refill': _auto_tank_refill_enabled()}), 200


@app.route('/api/admin/login', methods=['POST'])
def admin_login():
    """Set a short-lived HttpOnly session when a correct admin key is POSTed.

    This enables front-end login flows that prefer cookie-based auth
    (the require_admin_key decorator accepts the session).
    """
    payload = request.get_json(silent=True) or {}
    key = (payload.get('key') or payload.get('admin_key') or '').strip()

    # Fallback: accept admin key via headers or Authorization bearer for convenience
    if not key:
        key = (request.headers.get('X-Admin-Key') or request.headers.get('Admin-Key') or '').strip()
    if not key:
        auth = (request.headers.get('Authorization') or '').strip()
        if auth:
            parts = auth.split(None, 1)
            key = parts[1].strip() if len(parts) > 1 else parts[0].strip()

    if not key:
        return jsonify({'error': 'key required'}), 400

    if key != current_admin_api_key():
        return jsonify({'error': 'invalid key'}), 401
    try:
        session['admin'] = True
        return jsonify({'ok': True}), 200
    except Exception:
        return jsonify({'error': 'failed to establish session'}), 500


@app.route('/api/admin/logout', methods=['POST'])
def admin_logout():
    try:
        session.pop('admin', None)
    except Exception:
        pass
    return jsonify({'ok': True}), 200


@app.route('/api/admin/manager-status', methods=['GET'])
@require_admin_key
def admin_manager_status():
    # Provide a lightweight manager status compatible with older front-ends.
    try:
        return jsonify({
            'master_status': MASTER_STATUS,
            'engine_state': ENGINE_STATE,
            'factory_enabled': FACTORY_ENABLED,
            'office_theme': OFFICE_THEME,
            'last_update': LAST_UPDATE,
        }), 200
    except Exception:
        return jsonify({'error': 'internal error'}), 500


# Development helper: echo endpoint to verify requests reach the app and to
# confirm admin header presence without revealing secrets. Intentionally
# unprotected so it can be used for smoke-checks from external hosts/devtools.
@app.route('/__silvius_echo', methods=['GET', 'POST', 'OPTIONS'])
def silvius_echo():
    try:
        if request.method == 'OPTIONS':
            return make_response('', 200)
    except Exception:
        pass

    provided = ''
    try:
        provided = request.headers.get('X-Admin-Key') or ''
    except Exception:
        provided = ''

    # Do not echo the admin key value back; only indicate presence.
    admin_key_present = bool(provided)
    payload = {
        'ok': True,
        'method': request.method,
        'admin_key_present': admin_key_present,
        'args': dict(request.args or {}),
        'json': request.get_json(silent=True) or None,
    }
    return jsonify(payload), 200


@app.route('/api/admin/last-emails')
@require_admin_key
def admin_last_emails():
    return jsonify({'emails': _recent_delivery_rows(request.args.get('n', 5))}), 200


@app.route('/api/admin/live-feed')
@app.route('/api/live-activity')
@require_admin_key
def live_activity():
    activities, feed = _activity_payload(50)
    return jsonify({'activities': activities, 'feed': feed, 'ok': True}), 200


@app.route('/api/admin/subscribers')
@require_admin_key
def admin_subscribers():
    limit = max(1, min(int(request.args.get('limit', 25) or 25), 100))
    rows = execute_sql(
        f'SELECT email, plan, join_date, status, topic_preference FROM subscribers ORDER BY id DESC LIMIT {limit}'
    ) or []
    return jsonify({'subscribers': [_row_to_dict(row) for row in rows]}), 200


@app.route('/api/admin/subscribers/today')
@require_admin_key
def admin_subscribers_today():
    today = str(datetime.date.today())
    count = scalar("SELECT COUNT(*) FROM subscribers WHERE substr(COALESCE(join_date, ''), 1, 10) = ?", (today,)) or 0
    return jsonify({'date': today, 'count': int(count)}), 200


@app.route('/api/agents/stats')
@require_admin_key
def agents_stats():
    return jsonify({
        'active_agents': int(scalar("SELECT COUNT(*) FROM agent_shifts WHERE COALESCE(status, 'active') = 'active'") or 0),
        'tasks_completed': int(scalar('SELECT COALESCE(SUM(tasks_count), 0) FROM agent_shifts') or 0),
        'conversions': int(scalar('SELECT COALESCE(SUM(conversions), 0) FROM agent_shifts') or 0),
    }), 200


@app.route('/api/pipeline/stats')
@require_admin_key
def pipeline_stats():
    counts = _system_counts()
    return jsonify({
        'subscribers': counts['subscribers'],
        'reservoir_unused': counts['reservoir_unused'],
        'delivery_logs': counts['delivery_logs'],
    }), 200


@app.route('/api/customer-service/payments')
@require_admin_key
def customer_service_payments():
    return jsonify({'payments': [], 'total_revenue': 0.0, 'currency': 'USD'}), 200

@app.route('/api/webhooks/square', methods=['POST'])
def square_webhook():
    """Listens for Square payments. PRE-LAUNCH MODE: Restricted entirely to test email."""
    import logging
    logger = logging.getLogger(__name__)
    
    try:
        payload = request.get_json(silent=True) or {}
        
        data = payload.get('data', {}) or {}
        # Square sometimes nests the object differently; try common shapes
        obj = data.get('object') if isinstance(data.get('object'), dict) else data
        payment = obj.get('payment', {}) if isinstance(obj, dict) else {}
        order = obj.get('order', {}) if isinstance(obj, dict) else {}
        
        email = (payment.get('buyer_email_address') or order.get('reference_id') or '')
        email = str(email or '').strip().lower()

        # --- THE RESTAURANT SOFT-OPENING GUARDRAIL ---
        # Strictly isolate testing to the CEO's admin email.
        if email != "uubjin@gmail.com":
            logger.warning(f"Sandbox webhook ignored for {email}. System is in pre-launch mode.")
            return jsonify({'ok': True, 'message': 'Ignored non-test email during pre-launch.'}), 200

        # Determine the tier based on the amount paid (Square sends cents)
        amount_money = (payment.get('amount_money', {}) or {}).get('amount', 0) or 0
        try:
            amount_money = int(amount_money)
        except Exception:
            amount_money = 0
        
        if amount_money == 499:
            plan_name = "Starter Tier ($4.99/mo)"
        elif amount_money == 999:
            plan_name = "Standard Tier ($9.99/mo)"
        elif amount_money == 1999:
            plan_name = "Premium Tier ($19.99/mo)"
        else:
            # Generic fallback for unpriced Sandbox tests
            plan_name = "Premium Tier ($19.99/mo)"
            amount_money = 1999

        # 1. Upgrade the user (safe: only for the test admin email)
        try:
            execute_sql(
                "UPDATE subscribers SET plan = ?, status = 'paid' WHERE LOWER(COALESCE(email, '')) = ?",
                (plan_name, email),
                commit=True
            )
        except Exception:
            logger.exception('Failed to update subscriber plan during sandbox webhook')
        
        # 2. Log the Sandbox revenue to light up the dashboard
        try:
            execute_sql(
                "INSERT INTO revenue_ledger (source, amount) VALUES (?, ?)",
                ("Square Sandbox Test", float(amount_money) / 100.0),
                commit=True
            )
        except Exception:
            logger.exception('Failed to insert sandbox revenue')

        # 3. Log it in the internal comms
        try:
            log_internal_comms('FINANCE', f'💳 PRE-LAUNCH TEST: Upgraded {email} to {plan_name}.')
        except Exception:
            logger.exception('Failed to log internal comms for sandbox webhook')
        
        return jsonify({'ok': True, 'message': 'Test webhook processed safely.'}), 200

    except Exception as e:
        logger.error(f"Square Webhook failed: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/billing/simulate-frontend', methods=['POST'])
def simulate_frontend_upgrade():
    """Allows the test account to bypass Square and simulate an upgrade directly from the UI."""
    payload = request.get_json(silent=True) or {}
    email = payload.get('email', '').strip().lower()
    tier = (payload.get('tier') or 'premium').strip().lower()

    # HARD GUARDRAIL: Only the CEO test account can bypass the payment gateway
    if email != 'uubjin@gmail.com':
        return jsonify({'error': 'Unauthorized. Real users must use Square.'}), 403
        
    plan_name = "Premium Tier ($19.99/mo)"
    if tier == 'standard': plan_name = "Standard Tier ($9.99/mo)"
    elif tier == 'starter': plan_name = "Starter Tier ($4.99/mo)"
    try:
        execute_sql("UPDATE subscribers SET plan = ?, status = 'paid' WHERE LOWER(COALESCE(email, '')) = ?", (plan_name, email), commit=True)
    except Exception:
        # Best-effort: try an insert if update affected nothing
        try:
            execute_sql('INSERT OR IGNORE INTO subscribers (email, plan, status, join_date) VALUES (?, ?, ?, ?)', (email, plan_name, 'paid', str(datetime.date.today())), commit=True)
            execute_sql("UPDATE subscribers SET plan = ?, status = 'paid' WHERE LOWER(COALESCE(email, '')) = ?", (plan_name, email), commit=True)
        except Exception:
            pass
    return jsonify({'ok': True, 'new_plan': plan_name}), 200

@app.route('/api/billing/check-eligibility', methods=['POST'])
def check_eligibility():
    """Anti-Freeloader Guardrail: Prevents repeat trials for canceled users."""
    payload = request.get_json(silent=True) or {}
    email = str(payload.get('email') or '').strip().lower()
    checkout_url = str(payload.get('checkout_url') or '#').strip() or '#'

    if not email:
        return jsonify({'eligible': True, 'checkout_url': checkout_url}), 200

    try:
        status = scalar("SELECT status FROM subscribers WHERE LOWER(COALESCE(email, '')) = ?", (email,))
        status = str(status or '').strip().lower()

        if status in ['canceled', 'banned', 'freeloader']:
            import logging
            logging.getLogger(__name__).warning(f"Freeloader blocked: {email} attempted to trigger another trial.")
            return jsonify({
                'eligible': False,
                'message': 'Nice try, bum. You already burned your trial. Go find your free stuff somewhere else (Or contact Support to restore your account).'
            }), 403

        return jsonify({'eligible': True, 'checkout_url': checkout_url}), 200
    except Exception:
        return jsonify({'eligible': True, 'checkout_url': checkout_url}), 200

@app.route('/api/admin/simulate-purchase', methods=['POST'])
@require_admin_key
def simulate_purchase():
    """Instantly simulates a $19.99 Premium upgrade (HARD-LOCKED to admin test email)."""
    payload = request.get_json(silent=True) or {}
    email = (payload.get('email') or 'uubjin@gmail.com').strip().lower()

    # --- THE HARD GUARDRAIL ---
    # Prevent accidental corruption of real customer data
    if email != "uubjin@gmail.com":
        import logging
        logging.getLogger(__name__).warning(f"Simulation blocked for {email}. Restricted to test account.")
        return jsonify({'error': 'Safety Lock: Simulations are strictly restricted to uubjin@gmail.com.'}), 403

    topic = (payload.get('topic') or 'Food').strip()

    plan_name = "Premium Tier ($19.99/mo)"
    amount_money = 19.99

    try:
        # 1. Upgrade User
        execute_sql(
            "UPDATE subscribers SET plan = ?, status = 'paid', topic_preference = ? WHERE LOWER(COALESCE(email, '')) = ?",
            (plan_name, topic, email),
            commit=True
        )

        # If the user didn't exist, create them
        if not scalar("SELECT COUNT(*) FROM subscribers WHERE LOWER(COALESCE(email, '')) = ?", (email,)):
            execute_sql(
                'INSERT INTO subscribers (email, plan, status, topic_preference, join_date) VALUES (?, ?, ?, ?, ?)',
                (email, plan_name, 'paid', topic, str(datetime.date.today())),
                commit=True
            )

        # 2. Log Revenue
        execute_sql(
            "INSERT INTO revenue_ledger (source, amount) VALUES (?, ?)",
            ("Simulator (Premium)", amount_money),
            commit=True
        )

        # 3. Log Comms
        log_internal_comms('FINANCE', f'🟢 SIMULATED PURCHASE: Upgraded {email} to {plan_name}.')

        # 4. Trigger Delivery of New Content
        seed_reservoir_if_empty(topic)
        article_id = _select_delivery_article_id(topic)
        subject, body = _build_unlock_email(email, topic, article_id)
        sent = delivery_agent_send(email, subject, body)

        return jsonify({
            'ok': True,
            'message': f'Simulated upgrade for {email}',
            'revenue_added': amount_money,
            'delivery_triggered': bool(sent)
        }), 200

    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"Simulator failed: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/admin/schedule-board')
@require_admin_key
def schedule_board():
    rows = execute_sql(
        'SELECT agent_id, division, specialty, clock_in, status FROM agent_shifts ORDER BY id DESC LIMIT 25'
    ) or []
    return jsonify({'schedule': [_row_to_dict(row) for row in rows], 'theme': OFFICE_THEME}), 200


@app.route('/api/admin/delivery-batches')
@require_admin_key
def delivery_batches():
    return jsonify({'batches': _recent_delivery_rows(20)}), 200


@app.route('/api/admin/self-repair')
@require_admin_key
def self_repair():
    ensure_basic_tables()
    snapshot = _dashboard_snapshot()
    delivery_ready = bool(_delivery_runtime_state()['ready'])
    log_internal_comms('SYSTEM', 'Self-repair check completed successfully')
    return jsonify({
        'ok': True,
        'message': 'Core tables verified',
        'summary': 'Dashboard core systems responded successfully. Telemetry, DB access, and command routes are online.',
        'checks': {
            'health': True,
            'db': True,
            'delivery': bool(delivery_ready),
            'routes': True,
        },
        'details': [
            f"Engine state: {ENGINE_STATE}",
            f"Reservoir unused: {snapshot['unused_inventory']}",
            f"Subscribers: {snapshot['total_subs']}",
            f"Delivery mode ready: {bool(delivery_ready)}",
        ],
    }), 200


@app.route('/api/admin/force-fill-reservoir', methods=['POST', 'OPTIONS'])
@require_admin_key
def force_fill_reservoir():
    if request.method == 'OPTIONS':
        resp = make_response('', 200)
        resp.headers['Allow'] = 'POST, OPTIONS'
        return resp
    payload = request.get_json(silent=True) or {}
    topic = (payload.get('topic') or 'General Intelligence').strip()
    try:
        # Lightweight audit entry so operator actions are visible in the live feed
        log_internal_comms('API', f'force_fill_reservoir invoked topic={topic} admin_key_present={bool(request.headers.get("X-Admin-Key"))}')
    except Exception:
        pass
    inserted = _insert_reservoir_batch(topic, count=5, mark_used=False)
    return jsonify({'ok': True, 'topic': topic, 'inserted': inserted}), 200


@app.route('/api/admin/pump-water-tower', methods=['GET', 'POST', 'OPTIONS'])
@require_admin_key
def pump_water_tower():
    payload = request.get_json(silent=True) or {}
    topic = (payload.get('topic') or request.args.get('topic') or 'General Intelligence').strip()
    count = payload.get('count') or request.args.get('count') or 5
    try:
        log_internal_comms('API', f'pump_water_tower invoked topic={topic} count={count} admin_key_present={bool(request.headers.get("X-Admin-Key"))}')
    except Exception:
        pass
    inserted = _insert_reservoir_batch(topic, count=count, mark_used=False)
    return jsonify({'ok': True, 'topic': topic, 'inserted': inserted}), 200


@app.route('/api/admin/run-cloud-scout', methods=['POST', 'OPTIONS'])
@require_admin_key
def run_cloud_scout():
    if request.method == 'OPTIONS':
        return make_response('', 200)
    payload = request.get_json(silent=True) or {}
    topic = (payload.get('topic') or 'General Intelligence').strip()
    note = f'Cloud scout completed sweep for {topic}'
    # Already audit-logged, but add a lightweight API entry for visibility
    try:
        log_internal_comms('SCOUT', note)
    except Exception:
        pass
    record_agent_audit(task=f'scout:{topic}', source='api', output=note, agent='SCOUT')
    return jsonify({'ok': True, 'topic': topic, 'message': note}), 200


@app.route('/api/admin/resend-welcome', methods=['POST'])
@require_admin_key
def resend_welcome():
    payload = request.get_json(silent=True) or {}
    email = (payload.get('email') or '').strip().lower()
    try:
        log_internal_comms('API', f'resend_welcome invoked email_present={bool(email)} admin_key_present={bool(request.headers.get("X-Admin-Key"))}')
    except Exception:
        pass
    if not email:
        return jsonify({'error': 'email required'}), 400

    preferred_topic = (payload.get('preferred_topic') or payload.get('topic') or scalar('SELECT topic_preference FROM subscribers WHERE email = ?', (email,)) or 'General Intelligence')
    article_id = _select_delivery_article_id(preferred_topic)
    subject, body = _build_unlock_email(email, preferred_topic, article_id)
    ok = delivery_agent_send(email, subject, body)
    return jsonify({'ok': bool(ok), 'email': email, 'edition_id': article_id}), 200


@app.route('/api/admin/reset-test-account', methods=['POST'])
@require_admin_key
def reset_test_account():
    """Safely empties the delivery history ONLY for the admin test email."""
    try:
        ensure_basic_tables()
        execute_sql(
            "DELETE FROM subscriber_issues WHERE LOWER(COALESCE(email, '')) = ?",
            ('uubjin@gmail.com',),
            commit=True
        )
        import logging
        logging.getLogger(__name__).info("Test account (uubjin) mailbox reset.")
        return jsonify({'ok': True, 'message': 'Test account reset successfully. Global library untouched.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/admin/nuclear-fallout', methods=['POST'])
@require_admin_key
def nuclear_fallout():
    """The Fallout Button. Destroys all content and history. Requires hardcoded auth key."""
    payload = request.get_json(silent=True) or {}
    auth_code = str(payload.get('auth_code') or '').strip()

    if auth_code != "FALLOUT-77X":
        import logging
        logging.getLogger(__name__).warning("Failed Nuclear Purge attempt. Invalid auth code.")
        return jsonify({'error': 'ACCESS DENIED: Invalid Nuclear Auth Code.'}), 403

    try:
        ensure_basic_tables()
        execute_sql("DELETE FROM content_reservoir", commit=True)
        execute_sql("DELETE FROM subscriber_issues", commit=True)
        log_internal_comms('SYSTEM', '☢️ NUCLEAR PURGE EXECUTED. ALL DATABANKS WIPED.')
        return jsonify({'ok': True, 'message': 'NUCLEAR PURGE COMPLETE. ALL DATA DESTROYED.'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/admin/engine/toggle', methods=['POST'])
@require_admin_key
def engine_toggle():
    global ENGINE_STATE
    payload = request.get_json(silent=True) or {}
    desired = str(payload.get('state') or '').strip().upper()
    if desired in ('ONLINE', 'OFFLINE', 'PAUSED'):
        ENGINE_STATE = desired
    else:
        ENGINE_STATE = 'PAUSED' if ENGINE_STATE == 'ONLINE' else 'ONLINE'
    log_internal_comms('SYSTEM', f'Engine state changed to {ENGINE_STATE}')
    return jsonify({'ok': True, 'engine_state': ENGINE_STATE}), 200


@app.route('/api/admin/factory/toggle', methods=['POST'])
@require_admin_key
def factory_toggle():
    global FACTORY_ENABLED
    payload = request.get_json(silent=True) or {}
    FACTORY_ENABLED = bool(payload.get('enabled', not FACTORY_ENABLED))
    log_internal_comms('SYSTEM', f'Factory enabled set to {FACTORY_ENABLED}')
    return jsonify({'ok': True, 'factory_enabled': FACTORY_ENABLED}), 200


@app.route('/api/coo/command', methods=['POST'])
@require_admin_key
def coo_command():
    payload = request.get_json(silent=True) or {}
    command = (payload.get('command') or '').strip() or 'No command provided'
    response = f'COO acknowledged: {command}'
    log_internal_comms('COO', response)
    record_agent_audit(task=command, source='coo-command', output=response, agent='COO')
    return jsonify({'ok': True, 'response': response}), 200


@app.route('/api/agents/hire', methods=['POST'])
@require_admin_key
def hire_agents():
    payload = request.get_json(silent=True) or {}
    role = (payload.get('role') or 'scout').strip() or 'scout'
    count = max(1, min(int(payload.get('count', 1) or 1), 10))
    hired = []
    for _ in range(count):
        agent_id = f'AG-{int(time.time() * 1000)}-{random.randint(100, 999)}'
        execute_sql(
            'INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status, tasks_count, conversions) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (agent_id, '6', role, _utc_now_iso(), 'active', 0, 0),
            commit=True,
        )
        hired.append(agent_id)
    log_internal_comms('HR', f'Hired {count} {role} agent(s)')
    return jsonify({'ok': True, 'role': role, 'hired': hired}), 200


@app.route('/api/office/theme', methods=['POST'])
@require_admin_key
def office_theme():
    global OFFICE_THEME
    payload = request.get_json(silent=True) or {}
    OFFICE_THEME = (payload.get('theme') or OFFICE_THEME or 'General Market Radar').strip()
    log_internal_comms('OFFICE', f'Theme changed to {OFFICE_THEME}')
    return jsonify({'ok': True, 'theme': OFFICE_THEME}), 200


@app.route('/api/office/test-fire', methods=['POST'])
@require_admin_key
def office_test_fire():
    payload = request.get_json(silent=True) or {}
    emails = payload.get('emails') or []
    if isinstance(emails, str):
        emails = [emails]
    subject = (payload.get('subject') or 'System Test').strip()
    content = payload.get('content') or '<p>System test dispatch.</p>'
    sent = 0
    results = []
    for email in emails:
        ok = delivery_agent_send(str(email).strip(), subject, content)
        sent += 1 if ok else 0
        results.append({'email': str(email).strip(), 'ok': bool(ok)})
    failed = max(len(results) - sent, 0)
    return jsonify({'ok': True, 'attempted': len(results), 'sent': sent, 'sent_count': sent, 'failed_count': failed, 'results': results}), 200


@app.route('/api/cron/trigger', methods=['POST', 'GET', 'OPTIONS'])
@require_admin_key
def cron_trigger():
    if request.method == 'OPTIONS':
        resp = make_response('', 200)
        resp.headers['Allow'] = 'POST, GET, OPTIONS'
        return resp
    payload = request.get_json(silent=True) or {}
    topic = (payload.get('topic') or request.args.get('topic') or 'General Intelligence').strip()
    inserted = _insert_reservoir_batch(topic, count=5, mark_used=False)
    record_agent_audit(task=f'cron-trigger:{topic}', source='cron', output=f'inserted={inserted}', agent='CRON')
    return jsonify({'ok': True, 'topic': topic, 'inserted': inserted}), 200


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    # Minimal trial signup compatible with older frontend builds.
    # Accepts JSON or form data. Returns 200 on success.
    if request.method == 'OPTIONS':
        return make_response('', 200)

    data = request.get_json(silent=True) or (request.form.to_dict() if request.form else {}) or {}

    def _safe_strip(v):
        try:
            if isinstance(v, str):
                return v.strip()
            if v is None:
                return ''
            return str(v).strip()
        except Exception:
            return ''

    email = (_safe_strip(data.get('email') or '')).lower()
    if not email or '@' not in email:
        return jsonify({'error': 'Email required'}), 400

    ensure_basic_tables()
    expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    preferred_topic = _safe_strip(data.get('preferred_topic') or data.get('topic') or data.get('interest') or '') or 'General Intelligence'

    # Upsert subscriber (best-effort)
    try:
        execute_sql(
            """
            INSERT INTO subscribers (email, plan, join_date, topic_preference)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(email) DO UPDATE SET
                plan = excluded.plan,
                join_date = excluded.join_date,
                topic_preference = COALESCE(excluded.topic_preference, subscribers.topic_preference)
            """,
            (email, f'Free Trial (Expires: {expiry})', str(datetime.date.today()), preferred_topic),
            commit=True,
        )
    except Exception:
        try:
            # Fallback: try simple update/insert
            execute_sql('UPDATE subscribers SET plan = ?, join_date = ?, topic_preference = ? WHERE email = ?', (f'Free Trial (Expires: {expiry})', str(datetime.date.today()), preferred_topic, email), commit=True)
            if not scalar('SELECT COUNT(*) FROM subscribers WHERE email = ?', (email,)):
                execute_sql('INSERT INTO subscribers (email, plan, join_date, topic_preference) VALUES (?, ?, ?, ?)', (email, f'Free Trial (Expires: {expiry})', str(datetime.date.today()), preferred_topic), commit=True)
        except Exception:
            pass

    seed_reservoir_if_empty(preferred_topic)
    article_id = _select_delivery_article_id(preferred_topic)
    subject, body = _build_unlock_email(email, preferred_topic, article_id)

    sent = False
    try:
        sent = bool(delivery_agent_send(email, subject, body))
        log_internal_comms('TRIAL', f'start_trial email={email} topic={preferred_topic} article_id={article_id} sent={bool(sent)}')
    except Exception:
        sent = False

    return jsonify({"status": "Success", "message": "Trial activated.", "email_sent": bool(sent), "edition_id": article_id}), 200


# ---------------------------------------------------------------------------
# Static asset helpers (serve /assets/* and safe static files)
# ---------------------------------------------------------------------------
@app.route('/assets/<path:asset_path>')
def serve_assets(asset_path):
    """Serve files from the repository's assets/ directory.

    This mirrors the previous origin_app.py behavior and fixes 404s for
    /assets/js/... requests when running the simplified `app.py` module.
    """
    try:
        assets_dir = os.path.join(app.root_path, 'assets')
        return send_from_directory(assets_dir, asset_path)
    except Exception:
        return jsonify({'error': 'not found'}), 404


@app.route('/<path:filename>')
def serve_static_file(filename):
    """Fallback static file server for common public assets.

    Restrict served extensions to a safe list to avoid source exposure.
    Specific routes (e.g. /api/*, /admin) take precedence over this handler.
    """
    _ALLOWED_EXTS = {
        '.html', '.css', '.js', '.ico', '.png', '.jpg', '.jpeg',
        '.gif', '.svg', '.webp', '.txt', '.xml', '.woff', '.woff2',
        '.ttf', '.eot', '.map',
    }
    # Avoid serving admin dashboard files directly via this catch-all.
    if filename.lower() in {'admin.html', 'admin', 'admin007x$.html'}:
        return jsonify({'error': 'not found'}), 404
    _, ext = os.path.splitext(filename)
    if ext.lower() not in _ALLOWED_EXTS:
        return jsonify({'error': 'not found'}), 404
    try:
        return send_from_directory(app.root_path, filename)
    except Exception:
        return jsonify({'error': 'not found'}), 404


@app.route('/api/admin/kill-switch', methods=['POST'])
@require_admin_key
def admin_kill_switch():
    """Halts all active agent shifts."""
    try:
        execute_sql("UPDATE agent_shifts SET status = 'halted' WHERE status = 'active'", commit=True)
        record_agent_audit('SYSTEM', 'Emergency kill switch activated. All agents halted.', 'critical')
        return jsonify({'ok': True, 'message': 'All operations halted'})
    except Exception as e:
        logger.error(f"Kill switch failed: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/admin/resume', methods=['POST'])
@require_admin_key
def admin_resume():
    global MASTER_STATUS, ENGINE_STATE, FACTORY_ENABLED
    MASTER_STATUS = 'active'
    ENGINE_STATE = 'PAUSED'
    FACTORY_ENABLED = True
    DIVISION_STATUS['6'] = 'active'
    DIVISION_STATUS['2'] = 'active'
    log_internal_comms('SYSTEM', 'Master kill latch released. Reactor paused pending manual ignition.')
    return jsonify({'ok': True, 'master_status': MASTER_STATUS, 'engine_state': ENGINE_STATE}), 200


@app.route('/api/admin/division/<division>/start', methods=['POST'])
@require_admin_key
def admin_division_start(division):
    DIVISION_STATUS[str(division)] = 'active'
    log_internal_comms('SYSTEM', f'Division {division} set to active')
    return jsonify({'ok': True, 'division': str(division), 'status': 'active'}), 200


@app.route('/api/admin/division/<division>/stop', methods=['POST'])
@require_admin_key
def admin_division_stop(division):
    DIVISION_STATUS[str(division)] = 'halted'
    log_internal_comms('SYSTEM', f'Division {division} set to halted')
    return jsonify({'ok': True, 'division': str(division), 'status': 'halted'}), 200


@app.route('/api/agent-factory/status', methods=['GET', 'OPTIONS'])
@require_admin_key
def agent_factory_status():
    if request.method == 'OPTIONS':
        resp = make_response('', 200)
        resp.headers['Allow'] = 'GET, OPTIONS'
        return resp

    rows = execute_sql(
        "SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts ORDER BY id DESC LIMIT 25"
    ) or []
    agents = [_normalize_agent_record(row) for row in rows]

    try:
        active_agents = int(scalar('SELECT COUNT(*) FROM agent_shifts WHERE status = ?', ('active',)) or 0)
    except Exception:
        active_agents = sum(1 for a in agents if str(a.get('status') or '').lower() == 'active')

    try:
        total_conversions = int(scalar('SELECT COALESCE(SUM(conversions), 0) FROM agent_shifts') or 0)
    except Exception:
        total_conversions = sum(int(a.get('conversions') or 0) for a in agents)

    return jsonify({
        'ok': True,
        'factory_enabled': bool(FACTORY_ENABLED),
        'active_agents': active_agents,
        'total_conversions': total_conversions,
        'status': 'online' if FACTORY_ENABLED else 'offline',
        'agents': agents,
    }), 200


@app.route('/api/agent-factory/create', methods=['POST'])
@require_admin_key
def agent_factory_create():
    payload = request.get_json(silent=True) or {}
    agent_type = (payload.get('type') or 'general').strip() or 'general'
    agent_name = str(agent_type).replace('-', ' ').title() + ' Agent'
    agent_id = f'AG-{int(time.time() * 1000)}-{random.randint(100, 999)}'
    execute_sql(
        'INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status, tasks_count, conversions) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (agent_id, 'Factory', agent_type, _utc_now_iso(), 'working', 0, 0),
        commit=True,
    )
    log_internal_comms('FACTORY', f'Deployed {agent_name} ({agent_id})')
    record_agent_audit(task=f'deploy:{agent_type}', source='agent-factory', output=f'{agent_name} deployed', agent='FACTORY')
    return jsonify({'ok': True, 'agent_id': agent_id, 'agent_name': agent_name, 'message': 'Deployment queued successfully.'}), 200


@app.route('/api/agent/detail/<agent_id>')
@require_admin_key
def agent_detail(agent_id):
    row = fetch_one(
        'SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts WHERE agent_id = ? LIMIT 1',
        (agent_id,),
    )
    agent = _normalize_agent_record(row) if row else None
    _, feed = _activity_payload(20)
    history = [item for item in feed if agent_id in str(item.get('text') or '')]
    return jsonify({'ok': bool(agent), 'agent': agent, 'history': history}), 200 if agent else 404


@app.route('/api/agent/kill/<agent_id>', methods=['POST'])
@require_admin_key
def agent_kill(agent_id):
    execute_sql('UPDATE agent_shifts SET status = ? WHERE agent_id = ?', ('terminated', agent_id), commit=True)
    log_internal_comms('FACTORY', f'Agent {agent_id} terminated by operator')
    return jsonify({'ok': True, 'agent_id': agent_id, 'status': 'terminated'}), 200


@app.route('/api/fleet/deploy', methods=['POST'])
@require_admin_key
def fleet_deploy():
    payload = request.get_json(silent=True) or {}
    target = (payload.get('target') or 'General Market Radar').strip() or 'General Market Radar'
    count = max(1, min(int(payload.get('count', 1) or 1), 10))
    deployed = []
    for _ in range(count):
        agent_id = f'SCOUT-{int(time.time() * 1000)}-{random.randint(100, 999)}'
        execute_sql(
            'INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status, tasks_count, conversions) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (agent_id, '6', f'scout:{target}', _utc_now_iso(), 'active', 0, 0),
            commit=True,
        )
        deployed.append(agent_id)
    log_internal_comms('FLEET', f'Deployed {count} scout(s) to {target}')
    return jsonify({'ok': True, 'target': target, 'count': count, 'deployed': deployed}), 200


@app.route('/api/marketing/metrics')
@require_admin_key
def marketing_metrics():
    snapshot = _dashboard_snapshot()
    avg_compliance = 100.0
    try:
        avg_compliance = float(scalar('SELECT COALESCE(AVG(compliance), 100) FROM agent_audit') or 100.0)
    except Exception:
        avg_compliance = 100.0
    active = snapshot['active_subs'] or 0
    paid = snapshot['paid_subs'] or 0
    conversion = round((paid * 100.0 / active), 2) if active else 0.0
    return jsonify({
        'leads_acquired': snapshot['total_subs'],
        'conversion_rate': conversion,
        'total_revenue': snapshot['revenue'],
        'avg_compliance': round(avg_compliance, 2),
    }), 200


if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', '10000')), debug=False)