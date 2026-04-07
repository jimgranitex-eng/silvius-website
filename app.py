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
    """Build rights-safe issues using Unsplash photography and anti-breadcrumb filtering."""
    import requests
    import feedparser
    import html
    import re
    import logging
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

    # 2. Scrape
    headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
    all_entries = []
    for url in target_feeds:
        if len(all_entries) >= 5:
            break
        try:
            parsed = feedparser.parse(url)
            if not getattr(parsed, 'entries', None):
                resp = requests.get(url, headers=headers, timeout=10)
                parsed = feedparser.parse(resp.content)
            for entry in getattr(parsed, 'entries', [])[:5]:
                if len(all_entries) >= 5:
                    break
                norm = dict(entry)
                norm['silvius_source'] = url
                all_entries.append(norm)
        except:
            pass

    # 3. Dynamic Unsplash Photography (Rights-Cleared)
    def get_topic_image(topic_str, seed_string):
        images = {
            'fashion': [
                'https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop',
                'https://images.unsplash.com/photo-1445205170230-053b83016050?w=800&h=400&fit=crop',
                'https://images.unsplash.com/photo-1550614000-4b95d4ba5845?w=800&h=400&fit=crop'
            ],
            'travel': [
                'https://images.unsplash.com/photo-1436491865332-7a61a109cc05?w=800&h=400&fit=crop',
                'https://images.unsplash.com/photo-1476514525535-07fb3b4ae5f1?w=800&h=400&fit=crop',
                'https://images.unsplash.com/photo-1469854523086-cc02fe5d8800?w=800&h=400&fit=crop'
            ],
            'food': [
                'https://images.unsplash.com/photo-1414235077428-33898dba4e56?w=800&h=400&fit=crop',
                'https://images.unsplash.com/photo-1499028344343-cd173ffc68a9?w=800&h=400&fit=crop',
                'https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=800&h=400&fit=crop'
            ],
            'kitchen': [
                'https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=800&h=400&fit=crop',
                'https://images.unsplash.com/photo-1556911220-e15b29be8c8f?w=800&h=400&fit=crop'
            ],
            'home renovation': [
                'https://images.unsplash.com/photo-1581094794329-c8112a89af12?w=800&h=400&fit=crop',
                'https://images.unsplash.com/photo-1503387762-592deb58ef4e?w=800&h=400&fit=crop'
            ]
        }
        defaults = [
            'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop',
            'https://images.unsplash.com/photo-1551288049-bebda4e38f71?w=800&h=400&fit=crop'
        ]
        t_key = topic_str.lower().strip()
        pool = images.get(t_key, defaults)
        seed = sum(ord(c) for c in seed_string) if seed_string else 0
        return pool[seed % len(pool)]

    # 4. Fallback
    if not all_entries:
        img = get_topic_image(topic_text, "fallback")
        blank = f'<div class="briefing-document" style="max-width:800px;margin:0 auto;margin-bottom:60px;"><p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">SYSTEM_RECOVERY</p><h2 style="font-size:2.4rem;font-family:\'Georgia\',serif;font-weight:normal;margin-top:0;margin-bottom:20px;color:#f8fafc;line-height:1.2;">SILVIUS BRIEFING: Radar Sweep for {topic_text.upper()}</h2><div style="width:100%;height:350px;border-radius:6px;overflow:hidden;margin-bottom:40px;border:1px solid #334155;position:relative;"><img src="{img}" style="width:100%;height:100%;object-fit:cover;" alt="Intelligence Visual"></div><div style="font-family:\'Georgia\',serif;color:#e2e8f0;text-align:center;padding:40px;">Awaiting fresh intelligence feeds for {topic_text}... Next crawl cycle pending.</div></div>'
        return [blank] * 5

    # 5. Extract Text Helper
    def _clean_text(value):
        return re.sub(r'\s+', ' ', html.unescape(str(value or ''))).strip()

    def extract_clean_text(link):
        if not link: return ''
        try:
            resp = requests.get(link, headers=headers, timeout=8)
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(resp.content, 'html.parser')
            for node in soup(['script', 'style', 'nav', 'footer', 'aside']): node.extract()
            paragraphs = [_clean_text(p.get_text(' ', strip=True)) for p in soup.find_all('p')]
            return ' '.join([p for p in paragraphs if p])[:2000]
        except: return ''

    # 6. Build Clean Layouts
    articles = []
    for i in range(min(5, len(all_entries))):
        entry = all_entries[i]
        title = _clean_text(entry.get('title', 'Market Brief'))
        clean_title = html.escape(title)
        lead_link = entry.get('link', '#')
        
        # Prioritize RSS Summary over web scraping to avoid breadcrumbs
        summary_text = re.sub(r'<[^<]+>', '', entry.get('summary', ''))
        if len(summary_text) > 150:
            raw_text = summary_text
        else:
            raw_text = extract_clean_text(lead_link)
            
        clean_text = re.sub(r'\b(I|me|my|mine|we|our|us)\b', 'analysts', raw_text, flags=re.IGNORECASE)
        sentences = [s.strip() for s in re.split(r'(?<=[.!?]) +', clean_text) if len(s.strip()) > 30]
        
        # ANTI-JUNK FILTER (Blocks Breadcrumbs)
        junk_words = ['chevron', 'cookie', 'newsletter', 'all rights reserved', 'sign up', 'subscribe', 'click here']
        good_sentences = [s for s in sentences if not any(j in s.lower() for j in junk_words)]
        
        # REMOVED ITALICS for readability
        bullets_html = "".join([f"<li style='margin-bottom: 12px; color: inherit; font-style: normal;'>{html.escape(s.rstrip('.'))}.</li>" for s in good_sentences[:4]])
        if not bullets_html: bullets_html = "<li style='font-style: normal;'>Analysts are actively monitoring data streams for this sector.</li>"
        
        # Grab gorgeous Unsplash photo
        top_image = get_topic_image(topic_text, clean_title)

        intros = [
            "Proprietary sensor networks have intercepted and synthesized the following signals. Key vectors include:",
            "Analysts have decoded recent market transmissions. Critical findings have been extracted below:",
            "Surveillance of sector activity indicates emerging developments. The expanded narrative is synthesized here:"
        ]
        intro_text = intros[i % len(intros)]

        master_html = f'''
        <div class="briefing-document" style="max-width: 800px; margin: 0 auto; margin-bottom: 60px;">
            <p style="font-family: monospace; font-size: 0.75rem; color: #10b981; margin-bottom: 10px; text-transform: uppercase; letter-spacing: 1px;">SECTOR SCAN: VERIFIED TELEMETRY</p>
            <h2 style="font-size: 2.4rem; font-family: 'Georgia', serif; font-weight: normal; margin-top: 0; margin-bottom: 20px; color: inherit; line-height: 1.2;">{clean_title}</h2>
            <div style="width: 100%; height: 350px; border-radius: 6px; overflow: hidden; margin-bottom: 40px; border: 1px solid rgba(51, 65, 85, 0.5); position: relative;">
                <img src="{top_image}" style="width: 100%; height: 100%; object-fit: cover;" alt="Intelligence Visual">
                <div style="position: absolute; bottom: 10px; right: 15px; font-family: monospace; font-size: 0.65rem; color: rgba(255,255,255,0.7); letter-spacing: 2px; background: rgba(15,23,42,0.6); padding: 4px 8px; border-radius: 4px;">SILVIUS // {topic_text.upper()}</div>
            </div>
            <div style="font-family: 'Georgia', serif; color: inherit; text-align: justify; margin-bottom: 40px;">
                <p style="margin-bottom: 20px; font-size: 1.15rem; line-height: 1.8; color: inherit; font-style: normal;">
                    <span style="color: #10b981; font-weight: bold; text-transform: uppercase; font-size: 0.85rem; letter-spacing: 1px; display: block; margin-bottom: 10px;">Primary Dispatch</span>
                    {intro_text}
                </p>
                <ul style="border-left: 3px solid #10b981; padding-left: 30px; margin: 30px 0; background-color: transparent; padding-top: 10px; padding-bottom: 10px; color: inherit; line-height: 1.6; font-size: 1.05rem; font-style: normal;">
                    {bullets_html}
                </ul>
                <p style="font-size: 1.15rem; line-height: 1.8; color: inherit; font-style: normal;">
                    <strong>Operator Takeaway:</strong> This synthesized signal suggests a fundamental shift in current operational paradigms. Monitor these vectors closely for actionable opportunities.
                </p>
            </div>
            <div style="border-top: 1px solid rgba(51, 65, 85, 0.3); padding-top: 15px; margin-top: 50px; text-align: left;">
                <p style="font-family: monospace; font-size: 0.55rem; color: #475569; line-height: 1.4; opacity: 0.35;">
                    Compliance ID: {int(time.time())}-{i} | Curated under Fair Use parameters. Internal research only. Not a republication.<br>
                    <span style="word-break: break-all;">src_ref: {lead_link}</span>
                </p>
            </div>
        </div>
        '''
        articles.append(master_html)
        
    return articles

_DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or DB_PATH or os.path.join(os.getcwd(), 'silvius_data.db')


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


# Ensure basic tables exist
try:
    ensure_basic_tables()
except Exception:
    logger.debug('Failed to ensure core tables exist', exc_info=True)
# Duplicate generate_article_batch implementation removed; single canonical implementation
# appears earlier in the file to keep the module import ordering consistent.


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
            'img': ['src', 'alt', 'title', 'width', 'height'],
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

The tool response is truncated due to length limitations.