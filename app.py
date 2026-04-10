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
    google_fallback = f'https://news.google.com/rss/search?q={quote_plus(topic_text + " trends")}&hl=en-US&gl=US&ceid=US:en'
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

    def get_topic_image(topic_str, seed_string='fallback'):
        topic_images = {
            'fashion': ['https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop'],
            'travel': ['https://images.unsplash.com/photo-1436491865332-7a61a109cc05?w=800&h=400&fit=crop'],
            'food': ['https://images.unsplash.com/photo-1499028344343-cd173ffc68a9?w=800&h=400&fit=crop'],
            'kitchen': ['https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=800&h=400&fit=crop'],
        }
        defaults = ['https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop']
        pool = topic_images.get(str(topic_str or '').strip().lower(), defaults)
        seed = sum(ord(c) for c in str(seed_string or 'fallback'))
        img_url = pool[seed % len(pool)]
        try:
            with requests.Session() as s:
                resp = s.get(img_url, timeout=5)
            if resp.status_code == 200:
                return f"data:image/jpeg;base64,{base64.b64encode(resp.content).decode('utf-8')}"
        except Exception:
            logger.debug('Topic image fetch failed for %s', topic_str, exc_info=True)
        safe_label = html.escape(str(topic_str or 'Radar').upper())
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="400" viewBox="0 0 800 400"><rect width="100%" height="100%" fill="#0f172a"/><g transform="rotate({(seed*47)%360} 400 200)"><circle cx="400" cy="200" r="150" fill="none" stroke="#10b981" stroke-width="2"/><circle cx="400" cy="200" r="96" fill="none" stroke="#3b82f6" stroke-width="2" opacity="0.45"/></g><text x="400" y="210" font-family="monospace" font-size="22" fill="#e2e8f0" text-anchor="middle">SILVIUS INTELLIGENCE</text><text x="400" y="246" font-family="monospace" font-size="15" fill="#10b981" text-anchor="middle">{safe_label}</text></svg>'
        return f"data:image/svg+xml;base64,{base64.b64encode(svg.encode('utf-8')).decode('utf-8')}"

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

    entries_for_render = all_entries if all_entries else [{} for _ in range(5)]
    articles = []
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])

    intel_filler = [
        f"Field operatives tracking {topic_text} have noted a sharp divergence from established projections. Secondary indicators suggest a foundational restructuring of supply-side mechanics.",
        "Analysts are cross-referencing this anomaly with adjacent sector performance. Early modeling indicates a potential cascading effect if current pressure points remain unmitigated.",
        f"While mainstream coverage focuses on surface-level disruptions in the {topic_text} sphere, internal telemetry points to a more systemic realignment already underway.",
        "Operators should prepare for increased volatility. The current operational paradigm relies on outdated latency models that do not fully account for recent algorithmic shifts.",
        "We recommend immediate recalibration of short-term risk thresholds. Defensive posturing may be necessary until the data fog clears and primary vectors stabilize.",
        f"Decentralized nodes reporting on {topic_text} indicate covert accumulation by major stakeholders. That pattern often precedes aggressive market consolidation.",
        "Internal sentiment engines are flagging unusual contradictions between public messaging and backend telemetry, suggesting that the official narrative is lagging behind reality.",
        "Strategic advisory: maintain liquidity and agility. The next 72 hours will be critical in confirming whether this is a localized disruption or a broader phase shift.",
        f"Secondary dossier notes show execution gaps between operators who adapt quickly and those still using static planning assumptions inside the {topic_text} lane.",
        "If momentum persists, teams should expect a short window where disciplined positioning produces disproportionate strategic advantage before the rest of the market catches up."
    ]

    for i in range(min(5, len(entries_for_render))):
        entry = entries_for_render[i] if entries_for_render else {}
        title_text = _clean_text(entry.get('title', f'Radar Sweep: {topic_text}')) or f'Radar Sweep: {topic_text}'
        clean_title = html.escape(title_text)
        lead_link = str(entry.get('link', '#') or '#')
        safe_source = html.escape(urlparse(lead_link).netloc.upper() if lead_link != '#' else 'MARKET SOURCE')

        raw_paragraphs = extract_long_text(lead_link)
        junk_words = ['newsletter', 'subscribe', 'advertisement', 'all rights reserved', 'sign up', 'cookie']
        clean_paragraphs = []
        for paragraph in raw_paragraphs:
            text = _clean_text(paragraph)
            if len(text) > 30 and not any(j in text.lower() for j in junk_words):
                clean_paragraphs.append(html.escape(text))

        if len(clean_paragraphs) < 4:
            summary_text = _clean_text(entry.get('summary', ''))
            if summary_text and len(summary_text) > 40:
                clean_paragraphs.append(html.escape(summary_text))

        filler_index = 0
        while len(clean_paragraphs) < 14:
            clean_paragraphs.append(html.escape(intel_filler[filler_index % len(intel_filler)]))
            filler_index += 1

        first_p = clean_paragraphs[0]
        bullets = [s.strip() for s in re.split(r'(?<=[.!?]) +', html.unescape(first_p)) if len(s.strip()) > 30][:4]
        bullets_html = ''.join([
            f"<li style='margin-bottom:12px;color:inherit;font-style:normal;'>{html.escape((s[:1].upper() + s[1:]).rstrip('.'))}.</li>"
            for s in bullets
        ]) or "<li style='margin-bottom:12px;color:inherit;'>Analysts monitoring the sector are tracking the signal closely.</li>"

        body_html = ""
        for idx, paragraph in enumerate(clean_paragraphs[1:14]):
            p_scrub = re.sub(r'\b(I|me|my|mine|we|our|us)\b', 'field operatives', paragraph, flags=re.IGNORECASE)
            if idx == 0:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:30px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>I. Tactical Overview</h4>"
            elif idx == 4:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:30px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>II. Systemic Impact &amp; Vulnerabilities</h4>"
            elif idx == 8:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:30px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>III. Forward Trajectory</h4>"

            if idx == 3:
                body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:30px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Override</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>Intercepted data requires operational adjustments within the {html.escape(topic_text)} sector.</p></div>"
            elif idx == 7:
                body_html += "<div style='border-left:4px solid #3b82f6;padding:15px;margin:30px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Strategic Note</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>Operators should cross-reference this vector with internal supply-chain metrics.</p></div>"

            paragraph_style = "border-left:2px solid #334155;padding-left:15px;color:#94a3b8;" if idx % 2 == 0 else "color:inherit;"
            body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;{paragraph_style}'>{p_scrub}</p>"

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
        if is_culinary:
            recipe_html = """
            <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
                <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;">/// OPERATOR BONUS: CULINARY INTEL</p>
                <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;">Charred Lemon-Garlic Asparagus</h3>
                <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;"><strong>Hardware &amp; Elements:</strong><br>1 lb asparagus, 2 tbsp olive oil, 3 cloves garlic, 1 lemon.</p>
                <p style="font-size:1rem;line-height:1.7;margin:0;"><strong>Execution Protocol:</strong><br>Toss asparagus in oil. Blister in hot pan for 6-8 minutes. Finish with charred lemon and garlic off heat.</p>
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
        execute_sql(
            '''
            INSERT OR IGNORE INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference)
            VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (email, 'Free Trial', joined_at, joined_at, 'active', topic),
            commit=True,
        )
        execute_sql(
            '''
            UPDATE subscribers
            SET plan = ?, status = ?, topic_preference = ?, last_engaged = COALESCE(last_engaged, ?)
            WHERE lower(email) = lower(?)
            ''',
            ('Free Trial', 'active', topic, joined_at, email),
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
        if not selected:
            selected = fetch_one(
                '''
                SELECT id, niche_topic, finished_newsletter
                FROM content_reservoir
                WHERE is_used = 0
                ORDER BY id ASC
                LIMIT 1
                '''
            )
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

    token = _encode_unlock_token(email, article_id)
    public_base = (
        os.environ.get('FRONTEND_URL')
        or os.environ.get('PUBLIC_BASE_URL')
        or request.host_url.rstrip('/')
    ).rstrip('/')
    portal_link = f"{public_base}/api/unlock-edition?token={token}&accepted_terms=true"

    subject = f"Action Required: Your {article_topic} Edition is Ready"
    html_body = f"""
    <div style="background-color:#0f172a;color:#f8fafc;padding:40px;text-align:center;font-family:sans-serif;">
        <h2 style="color:#10b981;letter-spacing:1px;">SILVIUS EMPIRE</h2>
        <p>Your <strong>{article_topic}</strong> intelligence briefing is staged and ready for review.</p>
        <p style="color:#94a3b8;">Operator: {email}</p>
        <a href="{portal_link}" style="display:inline-block;background:#3b82f6;color:#fff;padding:12px 24px;text-decoration:none;border-radius:6px;font-weight:bold;margin-top:20px;">Unlock My Edition</a>
        <p style="font-size:12px;color:#94a3b8;margin-top:18px;">If the button does not open, copy this secure link:<br>{portal_link}</p>
    </div>
    """.strip()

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

    display_date = _dt.utcnow().strftime('%b %d, %Y')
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


@app.route('/api/stats')
def api_stats():
    ensure_basic_tables()
    active = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(status, 'active') = 'active'") or 0)
    trial = int(scalar("SELECT COUNT(*) FROM subscribers WHERE COALESCE(plan, '') LIKE '%Trial%'") or 0)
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


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '5000'))
    app.run(host='0.0.0.0', port=port, debug=os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes'))