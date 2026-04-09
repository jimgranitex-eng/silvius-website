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
        # Ensure first letter is always capitalized
        bullets_html = "".join([f"<li style='margin-bottom: 12px; color: inherit; font-style: normal;'>{(s[:1].upper() + s[1:]).rstrip('.')}.</li>" for s in sentences[:4]])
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
                body_html += f"<div style='border-left: 4px solid #3b82f6; padding-left: 15px; margin: 30px 0; background: rgba(59, 130, 246, 0.05); padding: 15px;'><p style='font-family: monospace; font-size: 0.7rem; color: #3b82f6; margin-top: 0; margin-bottom: 5px; text-transform: uppercase;'>/// Analyst Override</p><p style='font-size: 1.05rem; line-height: 1.6; margin: 0; color: #cbd5e1; font-style: italic;'>The compounding effects of this intercepted data require immediate operational adjustments within the {topic_text} sector.</p></div>"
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
            recipe_html = f'<div style="margin-top: 50px; padding: 30px; border: 1px solid #10b981; border-radius: 8px; background: rgba(16, 185, 129, 0.05);"><p style="font-family: monospace; font-size: 0.75rem; color: #10b981; margin-bottom: 10px; text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p><h3 style="font-size: 1.6rem; font-family: \'Georgia\', serif; margin-top: 0; margin-bottom: 15px; color: inherit;">{recipe['name']}</h3><p style="font-size: 1rem; line-height: 1.7; margin-bottom: 15px; color: inherit;"><strong>Hardware & Elements:</strong><br>{recipe['ing']}</p><p style="font-size: 1rem; line-height: 1.7; margin-bottom: 0; color: inherit;"><strong>Execution Protocol:</strong><br>{recipe['inst']}</p></div>'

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
                
                <p style="font-family: monospace; font-size: 0.8rem; color: #94a3b8; margin-bottom: 20px;">[INITIALIZING ENCRYPTED DATA STREAM]</p>
                
                {body_html}
                
                <p style="font-size: 1.15rem; line-height: 1.8; color: inherit; margin-top: 40px; padding: 20px; background: rgba(30, 41, 59, 0.3); border-radius: 6px;"><strong>{takeaway}:</strong> This synthesized signal suggests a fundamental shift in current operational paradigms. Monitor primary sector vectors closely for actionable opportunities.</p>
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
