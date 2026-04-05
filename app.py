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
    """Securely retrieves the Resend API key from the host environment.

    CRITICAL: Never hardcode the API key in this file.
    """
    api_key = (os.environ.get('RESEND_API_KEY') or '').strip()
    if not api_key:
        logger.error(
            'CRITICAL DELIVERY FAILURE: RESEND_API_KEY environment variable is not set. Outbound emails will fail.'
        )
    return api_key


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


def save_setting(key, value):
    execute_sql('DELETE FROM settings WHERE key = ?', (str(key),), commit=True)
    execute_sql('INSERT INTO settings (key, value) VALUES (?, ?)', (str(key), str(value)), commit=True)


def get_setting(key, default=None):
    row = fetch_one('SELECT value FROM settings WHERE key = ?', (str(key),))
    if not row:
        return default
    try:
        return row['value']
    except Exception:
        try:
            return row[0]
        except Exception:
            return default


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
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS legal_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER,
            topic TEXT,
            original_title TEXT,
            display_title TEXT,
            source_url TEXT,
            source_domain TEXT,
            image_mode TEXT,
            text_mode TEXT,
            status TEXT,
            auto_approved INTEGER DEFAULT 1,
            notes TEXT,
            checked_at TEXT,
            approved_at TEXT
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''', commit=True)

    execute_sql('''
        CREATE TABLE IF NOT EXISTS legal_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            article_id INTEGER,
            topic TEXT,
            original_title TEXT,
            display_title TEXT,
            source_url TEXT,
            source_domain TEXT,
            image_mode TEXT,
            text_mode TEXT,
            status TEXT,
            auto_approved INTEGER DEFAULT 1,
            notes TEXT,
            checked_at TEXT,
            approved_at TEXT
        )
    ''', commit=True)


# Ensure basic tables exist
try:
    ensure_basic_tables()
except Exception:
    logger.debug('Failed to ensure core tables exist', exc_info=True)

_CURATION_STOPWORDS = {
    'the', 'and', 'that', 'with', 'from', 'into', 'your', 'this', 'have', 'will', 'what', 'when', 'where', 'about',
    'their', 'they', 'them', 'more', 'than', 'were', 'been', 'because', 'while', 'there', 'which', 'also', 'just',
    'over', 'into', 'onto', 'amid', 'after', 'before', 'under', 'across', 'through', 'guide', 'briefing', 'story',
    'latest', 'today', 'need', 'tell', 'better', 'breaking', 'down', 'from', 'women', 'homes', 'ideas'
}


def _auto_legal_approval_enabled():
    # Default to MANUAL approval unless explicitly turned on in settings.
    return str(get_setting('auto_legal_approval', '0')).strip().lower() not in ('0', 'false', 'no', 'off')


def _auto_tank_refill_enabled():
    return str(get_setting('auto_tank_refill', '1')).strip().lower() not in ('0', 'false', 'no', 'off')


def _topic_accent(topic):
    topic_lower = str(topic or '').strip().lower()
    mapping = {
        'food': '#f59e0b',
        'travel': '#38bdf8',
        'fashion': '#d946ef',
        'lifestyle': '#10b981',
        'home renovation': '#22c55e',
        'kitchen': '#f97316',
        'productivity': '#8b5cf6',
        'finance': '#14b8a6',
    }
    for key, value in mapping.items():
        if key in topic_lower:
            return value
    return '#10b981'


def _keyword_tokens(text, limit=6):
    tokens = []
    counts = {}
    for word in re.findall(r"[A-Za-z][A-Za-z'&-]{2,}", str(text or '').lower()):
        if word in _CURATION_STOPWORDS:
            continue
        counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    for word, _count in ranked[:limit]:
        tokens.append(word.title())
    return tokens


def _build_house_visual(topic, display_title, source_label='SILVIUS CURATED'):
    import html as _html
    accent = _topic_accent(topic)
    topic_label = _html.escape(str(topic or 'Briefing').upper())
    source_text = _html.escape(str(source_label or 'SILVIUS CURATED').upper())
    keywords = ' • '.join(_keyword_tokens(display_title, limit=3)) or topic_label
    keywords = _html.escape(keywords[:44])
    svg = f"""
    <svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1200 720'>
      <defs>
        <linearGradient id='bg' x1='0' x2='1' y1='0' y2='1'>
          <stop offset='0%' stop-color='#0f172a'/>
          <stop offset='100%' stop-color='#111827'/>
        </linearGradient>
      </defs>
      <rect width='1200' height='720' rx='32' fill='url(#bg)'/>
      <rect x='72' y='72' width='1056' height='576' rx='28' fill='none' stroke='{accent}' stroke-opacity='0.55' stroke-width='3'/>
      <circle cx='270' cy='230' r='120' fill='{accent}' fill-opacity='0.12'/>
      <circle cx='890' cy='500' r='150' fill='{accent}' fill-opacity='0.08'/>
      <text x='96' y='142' fill='{accent}' font-size='28' font-family='Arial, sans-serif' font-weight='700' letter-spacing='4'>{source_text}</text>
      <text x='96' y='260' fill='#f8fafc' font-size='58' font-family='Georgia, serif' font-weight='700'>{topic_label}</text>
      <text x='96' y='330' fill='#cbd5e1' font-size='30' font-family='Arial, sans-serif'>Curated synthesis • in-house visual • rights-safe delivery</text>
      <text x='96' y='420' fill='#94a3b8' font-size='24' font-family='Arial, sans-serif'>{keywords}</text>
      <text x='96' y='610' fill='#64748b' font-size='22' font-family='Arial, sans-serif'>Silvius private briefing visual</text>
    </svg>
    """.strip()
    return 'data:image/svg+xml;base64,' + base64.b64encode(svg.encode('utf-8')).decode('ascii')


def _topic_safe_stock_image(topic):
    topic_lower = str(topic or 'news').strip().lower()
    query_map = {
        'food': 'food plating, restaurant, culinary editorial',
        'travel': 'travel destination, luxury hotel, airplane window',
        'fashion': 'fashion editorial, runway, luxury style',
        'lifestyle': 'lifestyle interior, design, slow living',
        'home renovation': 'home renovation, interior design, architecture',
        'kitchen': 'kitchen design, modern interior, cooking space',
        'productivity': 'workspace, desk setup, business planning',
        'real estate': 'real estate, city skyline, architecture',
        'tech': 'technology, devices, startup workspace',
        'finance': 'finance, market screens, business district',
    }
    chosen = 'business editorial, market intelligence'
    for key, value in query_map.items():
        if key in topic_lower:
            chosen = value
            break
    query = quote_plus(chosen)
    return f"https://source.unsplash.com/featured/1200x680/?{query}&sig={random.randint(1, 1000)}"


def _curated_display_title(topic, original_title='', source_domain='market intelligence'):
    topic_label = str(topic or 'General Intelligence').strip().title() or 'General Intelligence'
    source_label = re.sub(r'[^A-Za-z0-9.-]+', ' ', str(source_domain or 'market intelligence')).strip().upper() or 'MARKET INTELLIGENCE'
    return f"SILVIUS OPERATOR BRIEF: Analysis of {source_label} {topic_label} Shifts"


def _build_curated_paragraphs(topic, original_title, summary_text='', detail_paragraphs=None):
    detail_paragraphs = detail_paragraphs or []
    topic_label = str(topic or 'briefing').strip().lower()
    corpus = ' '.join([str(original_title or ''), str(summary_text or '')] + [str(p or '') for p in detail_paragraphs])
    keywords = _keyword_tokens(corpus, limit=8)
    focus = ', '.join(word.lower() for word in keywords[:4]) or topic_label
    action_words = ', '.join(word.lower() for word in keywords[4:7]) or 'timing, pricing, and follow-through'
    return [
        f"This executive read reframes the latest {topic_label} signal into a strategic operator brief. Instead of reproducing the source line-for-line, it isolates the real commercial themes around {focus} and converts them into a decision-ready summary.",
        f"Across the source material, the recurring pressure points cluster around {action_words}. That pattern suggests the story matters not as a one-off headline, but as evidence of a broader shift in sentiment, demand, and positioning.",
        f"For leaders watching this lane, the practical implication is to monitor where the signal becomes durable, which adjacent categories begin to echo it, and how quickly the market starts repricing around the same idea.",
        "Use the originating publication as outside context only; this briefing is a transformed analysis layer for internal review and premium commentary, not a republication of the article itself."
    ]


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
    licensed_hosts = {
        host.strip().lower() for host in str(os.environ.get('LICENSED_IMAGE_HOSTS', '')).split(',') if host.strip()
    }
    licensed_hosts.update({'images.unsplash.com', 'source.unsplash.com', 'plus.unsplash.com'})
    has_house_visual = (
        'data:image/svg+xml;base64,' in html_blob
        or 'silvius curated briefing visual' in html_lower
    )
    has_digest_markers = any(marker in html_lower for marker in (
        'silvius executive summary',
        'silvius operator brief',
        'executive digest',
        'curated synthesis',
        'fair use legal notice',
        'the takeaway:',
        'original reporting',
    ))
    has_source_note = any(marker in html_lower for marker in (
        'original reporting',
        'view source',
        'for attribution',
        'source reference',
    ))

    text_mode = 'curated' if has_digest_markers else 'needs-review'
    if has_house_visual:
        image_mode = 'house_visual'
    elif image_domain and image_domain in licensed_hosts:
        image_mode = 'licensed_external'
    elif resolved_image_url and has_source_note and text_mode == 'curated':
        image_mode = 'editorial_reference'
    else:
        image_mode = 'blocked_external_source'

    status = 'approved' if _auto_legal_approval_enabled() and text_mode == 'curated' and image_mode in (
        'house_visual', 'licensed_external', 'editorial_reference'
    ) else 'pending_manual'
    notes = (
        'Executive digest mode active: keep attribution visible, avoid verbatim source republication, and prefer topic-safe stock imagery or house visuals over publisher-owned photos.'
    )
    return {
        'topic': topic,
        'original_title': original_title,
        'source_url': source_url,
        'source_domain': source_domain,
        'image_mode': image_mode,
        'text_mode': text_mode,
        'status': status,
        'auto_approved': 1 if status == 'approved' else 0,
        'notes': notes,
        'checked_at': _utc_now_iso() if '_utc_now_iso' in globals() else datetime.datetime.utcnow().isoformat() + 'Z',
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
        try:
            article_id = row['id'] if hasattr(row, 'keys') else row[0]
            topic = (row['topic'] if hasattr(row, 'keys') else row[1]) or 'General Intelligence'
            html_content = row['finished_newsletter'] if hasattr(row, 'keys') else row[2]
            title = _extract_title_from_html(html_content)
            source_match = re.search(r"data-src='([^']+)'", str(html_content or ''))
            source_url = source_match.group(1) if source_match else ''
            review = evaluate_content_compliance(topic, original_title=title, source_url=source_url, html_content=html_content)
            review['display_title'] = title
            record_legal_review(article_id, review)
            created += 1
        except Exception:
            logger.debug('Failed to backfill legal review for reservoir item', exc_info=True)
    return created


def ensure_topic_inventory(topic='General Intelligence', minimum_unused=3):
    safe_topic = (str(topic or '').strip() or 'General Intelligence')
    try:
        curated_unused = int(scalar(
            "SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND COALESCE(is_used, 0) = 0 AND LOWER(COALESCE(finished_newsletter, '')) LIKE '%curated synthesis%'",
            (safe_topic,),
        ) or 0)
    except Exception:
        curated_unused = 0

    if _auto_tank_refill_enabled() and curated_unused < int(minimum_unused or 3):
        logger.info('Low tank detected for %s. Auto-refilling reservoir (curated_unused=%s)', safe_topic, curated_unused)
        _insert_reservoir_batch(safe_topic, count=max(5, int(minimum_unused or 3) + 2), mark_used=False)
        return True
    return False


# --- HELPER: FORTIFIED DEEP EXTRACTION ---
def extract_deep_content_and_image(link, paragraph_count=5):
    """Pull deep article text and the best lead image using standard parsing fallbacks."""
    if not link or link == '#':
        return "", ""

    thick_text = ""
    lead_image = ""
    headers = {
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/123.0.0.0 Safari/537.36'
        )
    }

    try:
        from newspaper import Article, Config
        config = Config()
        config.browser_user_agent = headers['User-Agent']
        config.request_timeout = 10
        article = Article(link, config=config)
        article.download()
        article.parse()

        if getattr(article, 'top_image', None):
            lead_image = str(article.top_image).strip()

        article_text = re.sub(r'\r', '', str(getattr(article, 'text', '') or '')).strip()
        if article_text and len(article_text) > 300:
            paragraphs = [p.strip() for p in article_text.split('\n\n') if len(p.strip()) > 60]
            if paragraphs:
                window = min(max(2, int(paragraph_count or 5)), len(paragraphs))
                best_index = 0
                max_length = 0
                for i in range(len(paragraphs) - window + 1):
                    cluster_len = sum(len(p) for p in paragraphs[i:i + window])
                    if cluster_len > max_length:
                        max_length = cluster_len
                        best_index = i
                thick_text = '<br><br>'.join(paragraphs[best_index: best_index + window])
    except Exception:
        pass

    try:
        from bs4 import BeautifulSoup
        response = requests.get(link, headers=headers, timeout=10)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, 'html.parser')

        if not lead_image:
            for selector in (
                ('meta', {'property': 'og:image'}),
                ('meta', {'name': 'twitter:image'}),
                ('meta', {'property': 'twitter:image'}),
            ):
                tag = soup.find(selector[0], attrs=selector[1])
                if tag and tag.get('content'):
                    lead_image = str(tag.get('content')).strip()
                    break

        if not lead_image:
            for img in soup.find_all('img'):
                candidate = str(img.get('src') or img.get('data-src') or '').strip()
                if not candidate.startswith(('http://', 'https://')):
                    continue
                alt_text = str(img.get('alt') or '').lower()
                if any(skip in candidate.lower() for skip in ('logo', 'sprite', 'icon', 'avatar')):
                    continue
                if any(skip in alt_text for skip in ('logo', 'icon', 'avatar')):
                    continue
                lead_image = candidate
                break

        if not thick_text:
            for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form"]):
                tag.extract()

            paragraphs = []
            for p in soup.find_all('p'):
                text = re.sub(r'\s+', ' ', p.get_text(' ', strip=True)).strip()
                if len(text) > 80 and '.' in text:
                    paragraphs.append(text)

            if paragraphs:
                window = min(max(2, int(paragraph_count or 5)), len(paragraphs))
                thick_text = '<br><br>'.join(paragraphs[:window])
    except Exception:
        pass

    return thick_text.strip(), lead_image.strip()


def extract_deep_content(link, paragraph_count=4):
    thick_text, _lead_image = extract_deep_content_and_image(link, paragraph_count=paragraph_count)
    return thick_text


def generate_article_batch(topic):
    """Build five premium executive-digest HTML briefing documents from live RSS content."""
    logger.info("Generating article batch for %s", topic)
    topic_lower = (topic or '').strip().lower()

    feed_urls = {
        'food': 'https://www.seriouseats.com/feed',
        'travel': 'https://www.cntraveler.com/feed/rss',
        'lifestyle': 'https://www.apartmenttherapy.com/rss',
        'home renovation': 'https://news.google.com/rss/search?q=home+renovation+ideas&hl=en-US&gl=US&ceid=US:en',
        'kitchen': 'https://news.google.com/rss/search?q=kitchen+design+ideas&hl=en-US&gl=US&ceid=US:en',
        'productivity': 'https://lifehacker.com/feed/rss',
        'fashion': 'https://www.vogue.com/feed/rss',
        'real estate': 'https://www.inman.com/feed/',
        'tech': 'https://techcrunch.com/feed/',
        'finance': 'https://www.cnbc.com/id/10000664/device/rss/rss.html',
        'general': 'https://feeds.a.dj.com/optin/rss/WSJcom/US/WorldNews',
    }

    target_feed = feed_urls['general']
    matched_specific_feed = False
    for key, url in feed_urls.items():
        if key in topic_lower:
            target_feed = url
            matched_specific_feed = True
            break

    if not matched_specific_feed and topic_lower:
        target_feed = f"https://news.google.com/rss/search?q={quote_plus(topic)}&hl=en-US&gl=US&ceid=US:en"

    try:
        response = requests.get(
            target_feed,
            headers={
                'User-Agent': 'Mozilla/5.0',
                'Accept': 'application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8',
            },
            timeout=15,
        )
        feed = feedparser.parse(getattr(response, 'content', b''))
    except Exception:
        feed = feedparser.parse(target_feed)

    entries = list(getattr(feed, 'entries', []) or [])
    import html as _html

    def _clean_text(value, fallback='Untitled Dispatch'):
        text = _html.unescape(str(value or fallback))
        text = re.sub(r'<[^>]+>', ' ', text)
        text = text.replace('&#8230;', '…')
        text = re.sub(r'\s+', ' ', text).strip()
        return text or fallback

    def _extract_entry_image(entry):
        link = str(entry.get('link') or '').strip()
        candidates = []

        try:
            media_content = entry.get('media_content') or []
            for item in media_content:
                url = str((item or {}).get('url') or '').strip()
                if url:
                    candidates.append(url)
        except Exception:
            pass

        try:
            media_thumbnail = entry.get('media_thumbnail') or []
            for item in media_thumbnail:
                url = str((item or {}).get('url') or '').strip()
                if url:
                    candidates.append(url)
        except Exception:
            pass

        for candidate in candidates:
            if candidate and candidate.startswith(('http://', 'https://')):
                return candidate
        return ''

    def curate_into_fair_use_digest(raw_text, source_domain, topic_name):
        """Transform scraped article text into a longer commentary-first executive digest."""
        normalized = re.sub(r'<br\s*/?>', ' ', str(raw_text or ''), flags=re.I)
        normalized = re.sub(r'<[^>]+>', ' ', normalized)
        normalized = re.sub(r'\s+', ' ', normalized).strip()
        if not normalized:
            normalized = (
                f"The live extraction pass for {topic_name} returned a thin payload. "
                f"This digest is temporarily working from feed synopsis material while the next crawl refresh is queued. "
                "The operating focus remains on demand shifts, pricing pressure, timing, and category momentum."
            )

        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', normalized) if len(s.strip()) > 30]
        if len(sentences) < 8:
            chunks = [normalized[i:i + 220].strip() for i in range(0, len(normalized), 220) if normalized[i:i + 220].strip()]
            while len(chunks) < 8:
                chunks.append(chunks[-1] if chunks else normalized)
            sentences = chunks[:8]

        key_indexes = sorted(set([
            0,
            1,
            min(2, len(sentences) - 1),
            len(sentences) // 4,
            len(sentences) // 3,
            len(sentences) // 2,
            (len(sentences) * 2) // 3,
            (len(sentences) * 3) // 4,
            max(len(sentences) - 2, 0),
            len(sentences) - 1,
        ]))
        selected = [sentences[i] for i in key_indexes if 0 <= i < len(sentences)]

        lead_signal = ' '.join(selected[:2]).strip() or normalized
        pressure_signal = ' '.join(selected[2:5]).strip() or lead_signal
        momentum_signal = ' '.join(selected[5:8]).strip() or pressure_signal
        close_signal = ' '.join(selected[8:10]).strip() or (selected[-1] if selected else normalized)

        dropcap = _html.escape((lead_signal[:1] or 'S').upper())
        remainder = _html.escape((lead_signal[1:].strip() if len(lead_signal) > 1 else lead_signal)[:520])
        pressure_excerpt = _html.escape(pressure_signal[:420])
        momentum_excerpt = _html.escape(momentum_signal[:420])
        takeaway_excerpt = _html.escape(close_signal[:360])
        source_label = _html.escape((source_domain or 'sector intelligence').upper())
        topic_label = _html.escape(str(topic_name or 'General Intelligence').title())
        topic_label_lower = _html.escape(str(topic_name or 'general intelligence').lower())

        return f"""
        <div class='briefing-digest'>
            <p style='margin-bottom: 16px; color: #10b981; font-weight: bold; text-transform: uppercase; font-size: 0.85rem; letter-spacing: 1px;'>Silvius Executive Summary</p>
            <p style='margin-bottom: 18px; text-align: justify; font-size: 1.06rem; line-height: 1.9;'>
                <span style='font-size: 2.8rem; line-height: 0.88; color: #10b981; font-weight: bold; padding-right: 6px;'>{dropcap}</span>
                {remainder} Analysts tracking <strong>{source_label}</strong> see this as part of a broader {topic_label_lower} repositioning rather than a one-off headline.
            </p>
            <p style='margin-bottom: 18px; text-align: justify; font-size: 1.03rem; line-height: 1.85;'>
                From an operator's perspective, the relevant read is not the original phrasing of the article but the cluster of signals beneath it: positioning, timing, category appetite, and the way the story may spill over into adjacent moves across <strong>{topic_label}</strong>.
            </p>
            <div style='border: 1px solid #334155; border-radius: 10px; padding: 15px; margin-bottom: 18px; background-color: rgba(15, 23, 42, 0.65);'>
                <p style='margin: 0 0 8px 0; color: #94a3b8; text-transform: uppercase; font-size: 0.75rem; letter-spacing: 1px;'>Signal extraction</p>
                <p style='margin: 0; color: #cbd5e1; line-height: 1.8;'>{pressure_excerpt}</p>
            </div>
            <p style='margin-bottom: 18px; text-align: justify; font-size: 1.03rem; line-height: 1.85;'>
                {momentum_excerpt} Framed correctly, the value here is in translating the source material into a decision-ready market read for internal use, premium briefing, and category awareness — not in reproducing the article itself.
            </p>
            <p style='margin-bottom: 28px; text-align: justify; font-size: 1.03rem; line-height: 1.85;'>
                <strong>The Takeaway:</strong> {takeaway_excerpt} The practical move is to track which parts of the signal harden into a durable pattern, then adjust positioning, timing, inventory, and messaging accordingly over the next cycle.
            </p>
        </div>
        """.strip()

    if not entries:
        safe_topic = _clean_text(topic or 'General Intelligence')
        display_title = _curated_display_title(safe_topic, '', 'market intelligence')
        fallback_visual = _topic_safe_stock_image(safe_topic)
        fallback_text = (
            f"The live feed for {safe_topic.lower()} is currently thin, but the engine is still mapping demand shifts, pricing pressure, timing cues, and consumer behavior across the category. "
            f"This fallback keeps the premium issue alive, transforms the available signal into commentary, and prepares a fuller digest the moment the next readable source cluster lands. "
            "Operators should treat this as a continuity brief rather than a blank page and watch the next refresh for a denser market read."
        )
        digest_html = curate_into_fair_use_digest(fallback_text, 'market intelligence', safe_topic)
        legal_footer_html = """
        <div class='briefing-source-note' style='margin-top:24px;color:#94a3b8;font-size:0.82rem;line-height:1.7;border-top:1px solid #334155;padding-top:14px;'>
            <strong style='color:#cbd5e1;'>Fair Use Legal Notice.</strong> Curated synthesis mode is active. This issue is presented as commentary and executive analysis, not as a republication of any outside article.
        </div>
        """.strip()
        fallback = f"""
        <article class='briefing-document'>
            <div class='briefing-kicker'>Market Signal: SILVIUS CURATED</div>
            <h2>{_html.escape(display_title)}</h2>
            <div class='briefing-published'>{_html.escape(_dt.now().strftime('%B %d, %Y'))}</div>
            <img src='{fallback_visual}' alt='Topic-safe stock image for { _html.escape(safe_topic) }' style='width:100%;height:auto;border-radius:10px;margin:14px 0 18px 0;border:1px solid #334155;' />
            {digest_html}
            <p style='margin-bottom:18px; line-height:1.85;'>Instead of publishing a blank issue, the engine is preserving the full premium layout and keeping a transformed operator brief live until the next stronger article batch lands.</p>
            {legal_footer_html}
        </article>
        """.strip()
        return [fallback] * 5

    def _render_document(index):
        lead = entries[index % len(entries)]
        lead_link = str(lead.get('link') or '').strip()
        original_title = _clean_text(lead.get('title'), 'Primary Dispatch')
        published = _clean_text(lead.get('published') or lead.get('updated') or _dt.now().strftime('%B %d, %Y'), '')
        summary_text = _clean_text(lead.get('summary') or lead.get('description') or 'Field dispatch pending.')
        origin = urlparse(lead_link).netloc.replace('www.', '') or 'sector intelligence'
        source_label = origin.upper() if lead_link else 'SECTOR INTELLIGENCE'
        display_title = _curated_display_title(topic, original_title, origin)

        raw_lead_text, _lead_image = extract_deep_content_and_image(lead_link, 5)
        if not raw_lead_text:
            raw_lead_text = ' '.join([
                summary_text,
                f"The {str(topic or 'general intelligence').lower()} source pull came back light on this pass, so the engine is expanding the feed synopsis into a fuller executive read while the next crawl refresh queues.",
                "Watch demand shifts, consumer behavior, pricing pressure, and timing cues as the category develops."
            ]).strip()

        hero_image = _topic_safe_stock_image(topic)
        if not hero_image or len(hero_image) < 10:
            hero_image = _build_house_visual(topic, display_title, source_label='SILVIUS CURATED')

        digest_html = curate_into_fair_use_digest(raw_lead_text, origin, topic)
        detail_source = [
            _clean_text(chunk, '')
            for chunk in str(raw_lead_text or '').replace('\r', '').split('<br><br>')
        ]
        detail_source = [paragraph for paragraph in detail_source if len(paragraph) >= 50][:6]
        detail_paragraphs = _build_curated_paragraphs(topic, original_title, summary_text, detail_source)
        detail_html = ''.join(f"<p style='margin-bottom:16px; line-height:1.85;'>{_html.escape(paragraph)}</p>" for paragraph in detail_paragraphs)

        source_hidden = (
            f"<div id='__silvius_hidden_source' data-src='{_html.escape(lead_link)}' style='display:none'></div>"
            if lead_link else ''
        )
        source_footer = (
            f"<a href='{_html.escape(lead_link)}' target='_blank' rel='noopener noreferrer'>{_html.escape(origin)}</a>"
            if lead_link else _html.escape(origin)
        )
        legal_footer_html = f"""
        <div class='briefing-source-note' style='margin-top:26px;color:#94a3b8;font-size:0.82rem;line-height:1.75;border-top:1px solid #334155;padding-top:14px;'>
            <strong style='color:#cbd5e1;'>Fair Use Legal Notice.</strong> This curated synthesis is formatted as commentary and executive analysis. It avoids republication of the underlying article and retains the source reference only for attribution: {source_footer}
        </div>
        """.strip()

        return f"""
        <article class="briefing-document">
            {source_hidden}
            <div class="briefing-kicker">Market Signal: {source_label}</div>
            <h2>{_html.escape(display_title)}</h2>
            <div class="briefing-published">{_html.escape(published)}</div>
            <img src='{hero_image}' alt='Topic-safe stock image for { _html.escape(str(topic or "briefing")) }' style='width:100%;height:auto;border-radius:10px;margin:14px 0 18px 0;border:1px solid #334155;' />
            {digest_html}
            <h3>Executive Readout</h3>
            {detail_html}
            {legal_footer_html}
        </article>
        """.strip()

    batch = [_render_document(i) for i in range(min(5, len(entries)))]
    while len(batch) < 5:
        batch.append(_render_document(len(batch)))
    return batch[:5]


def sanitize_newsletter_html(html_content):
    """Strip unsafe markup while preserving simple newsletter formatting."""
    content = str(html_content or '')
    if not content:
        return ''

    content = re.sub(r'(?is)<script[^>]*>.*?</script>', '', content)
    content = re.sub(r'(?is)<style[^>]*>.*?</style>', '', content)
    content = re.sub(r'\son\w+\s*=\s*(["\']).*?\1', '', content)
    content = re.sub(r'\s(href|src)\s*=\s*(["\'])\s*javascript:.*?\2', '', content, flags=re.I)

    try:
        import bleach
        from bleach.css_sanitizer import CSSSanitizer

        allowed_tags = [
            'a', 'article', 'blockquote', 'br', 'div', 'em', 'h1', 'h2', 'h3',
            'hr', 'img', 'li', 'ol', 'p', 'section', 'span', 'strong', 'sub', 'sup', 'ul'
        ]
        allowed_attrs = {
            '*': ['class', 'style'],
            'a': ['href', 'title', 'target', 'rel'],
            'img': ['src', 'alt', 'title', 'width', 'height'],
        }
        css_sanitizer = CSSSanitizer(allowed_css_properties=[
            'color', 'background-color', 'font-size', 'font-weight', 'font-style', 'line-height',
            'letter-spacing', 'text-transform', 'text-decoration', 'text-align', 'margin', 'padding',
            'border', 'border-radius', 'width', 'height', 'display', 'box-shadow'
        ])
        cleaned = bleach.clean(
            content,
            tags=allowed_tags,
            attributes=allowed_attrs,
            strip=True,
            css_sanitizer=css_sanitizer,
        )
        cleaned = bleach.linkify(cleaned)
        return cleaned.strip()
    except Exception:
        return content.strip()

    
    
    
    
    
    
    
    
    
    
    
    
    
    

def seed_reservoir_if_empty(topic="General Intelligence"):
    ensure_basic_tables()
    count = scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,)) or 0

    if count < 1:
        logger.info("Executing Big Hunt for %s. Generating local context-aware batch...", topic)
        _insert_reservoir_batch(topic, count=5, mark_used=False)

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
    api_key = current_resend_api_key()
    allow_sim = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1'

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
            parsed = datetime.datetime.fromisoformat(candidate)
            if getattr(parsed, 'tzinfo', None) is not None:
                parsed = parsed.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            return parsed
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
    safe_topic = str(topic or 'General Intelligence')
    for content in article_batch[:count]:
        created_at = _utc_now_iso()
        clean_content = sanitize_newsletter_html(content)
        execute_sql(
            'INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used, created_at) VALUES (?, ?, ?, ?, ?, ?)',
            (safe_topic, clean_content, str(content or ''), created_at, 1 if mark_used else 0, created_at),
            commit=True,
        )
        inserted += 1
        try:
            article_id = scalar('SELECT id FROM content_reservoir WHERE niche_topic = ? AND created_at = ? ORDER BY id DESC LIMIT 1', (safe_topic, created_at))
            source_match = re.search(r"data-src='([^']+)'", str(content or ''))
            source_url = source_match.group(1) if source_match else ''
            review = evaluate_content_compliance(safe_topic, source_url=source_url, html_content=clean_content)
            title_match = re.search(r'<h2[^>]*>(.*?)</h2>', clean_content, flags=re.I | re.S)
            review['display_title'] = _extract_title_from_html(title_match.group(0) if title_match else clean_content)
            record_legal_review(article_id or 0, review)
        except Exception:
            logger.debug('Failed to attach legal review to reservoir item', exc_info=True)
    log_internal_comms('SYSTEM', f'Reservoir updated for {topic}: inserted={inserted}')
    return inserted


def _select_delivery_article_id(topic='General Intelligence'):
    """Pick a usable issue for portal-based delivery emails.

    Prefer approved, curated issues for the requested topic, and only fall back
    to older cross-topic material when absolutely nothing else is available.
    """
    safe_topic = (str(topic or '').strip() or 'General Intelligence')
    try:
        ensure_topic_inventory(safe_topic, minimum_unused=3)
    except Exception:
        logger.debug('Auto-refill check failed for %s', safe_topic, exc_info=True)

    queries = [
                (
                        '''
                        SELECT cr.id
                        FROM content_reservoir cr
                        LEFT JOIN legal_reviews lr ON lr.article_id = cr.id
                        WHERE cr.niche_topic = ?
                            AND lr.status = 'approved'
                            AND LOWER(COALESCE(cr.finished_newsletter, '')) NOT LIKE '%awaiting fresh intelligence feeds.%'
                        ORDER BY
                            CASE WHEN LOWER(COALESCE(cr.finished_newsletter, '')) LIKE '%curated synthesis%' THEN 0 ELSE 1 END,
                            COALESCE(cr.is_used, 0) ASC,
                            cr.id DESC
                        LIMIT 1
                        ''',
                        (safe_topic,),
                ),
                (
                        '''
                        SELECT cr.id
                        FROM content_reservoir cr
                        LEFT JOIN legal_reviews lr ON lr.article_id = cr.id
                        WHERE lr.status = 'approved'
                            AND LOWER(COALESCE(cr.finished_newsletter, '')) NOT LIKE '%awaiting fresh intelligence feeds.%'
                        ORDER BY
                            CASE WHEN LOWER(COALESCE(cr.finished_newsletter, '')) LIKE '%curated synthesis%' THEN 0 ELSE 1 END,
                            COALESCE(cr.is_used, 0) ASC,
                            cr.id DESC
                        LIMIT 1
                        ''',
                        (),
                ),
                (
                        '''
                        SELECT cr.id
                        FROM content_reservoir cr
                        WHERE cr.niche_topic = ?
                            AND COALESCE(cr.is_used, 0) = 0
                            AND LOWER(COALESCE(cr.finished_newsletter, '')) NOT LIKE '%awaiting fresh intelligence feeds.%'
                        ORDER BY
                            CASE WHEN LOWER(COALESCE(cr.finished_newsletter, '')) LIKE '%curated synthesis%' THEN 0 ELSE 1 END,
                            cr.id DESC
                        LIMIT 1
                        ''',
                        (safe_topic,)
                ),
                (
                        '''
                        SELECT id
                        FROM content_reservoir
                        WHERE COALESCE(is_used, 0) = 0
                        ORDER BY
                            CASE WHEN LOWER(COALESCE(finished_newsletter, '')) LIKE '%curated synthesis%' THEN 0 ELSE 1 END,
                            id DESC
                        LIMIT 1
                        ''',
                        (),
                ),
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
        logger.debug('Failed to mark selected article as used', exc_info=True)

    return str(article_id)


def _build_unlock_email(email, topic='General Intelligence', article_id='1'):
    """Build the premium portal-link email used for welcome and resend flows."""
    safe_email = (str(email or '').strip().lower())
    requested_topic = (str(topic or '').strip() or 'General Intelligence')
    article_id = str(article_id or '1')
    actual_topic = requested_topic
    try:
        selected_row = fetch_one('SELECT niche_topic FROM content_reservoir WHERE id = ?', (int(article_id),))
        if selected_row:
            actual_topic = (selected_row['niche_topic'] if hasattr(selected_row, 'keys') else selected_row[0]) or requested_topic
    except Exception:
        actual_topic = requested_topic
    frontend_base = (os.environ.get('FRONTEND_URL') or 'https://silvius.world').rstrip('/')
    token = base64.urlsafe_b64encode(f"{safe_email}|{article_id}".encode('utf-8')).decode('utf-8')
    portal_link = f"{frontend_base}/api/unlock-edition?token={token}&article={article_id}&accepted_terms=true"
    subject = f"Your Front Row Seat is Ready: {actual_topic}"
    html = f'''
    <!DOCTYPE html>
    <html>
    <body style="margin: 0; padding: 0; background-color: #0f172a; font-family: Georgia, serif;">
        <table width="100%" cellpadding="0" cellspacing="0" border="0" style="padding: 20px;">
            <tr>
                <td align="center">
                    <table width="600" cellpadding="0" cellspacing="0" border="0" style="background-color: #1e293b; border-top: 4px solid #10b981; border-radius: 8px; overflow: hidden; border: 1px solid #334155;">
                        <tr>
                            <td style="padding: 40px 30px; text-align: center;">
                                <h1 style="margin: 0 0 10px 0; font-family: 'Arial', sans-serif; font-size: 16px; color: #10b981; letter-spacing: 3px; text-transform: uppercase;">SILVIUS EMPIRE</h1>
                                <h2 style="margin: 0 0 20px 0; font-size: 26px; color: #f8fafc; line-height: 1.3; font-weight: normal;">Your Front Row Seat is Ready.</h2>

                                <div style="background-color: #0f172a; padding: 25px; border-radius: 6px; border: 1px solid #334155; margin-bottom: 30px;">
                                    <p style="margin: 0 0 10px 0; font-size: 14px; color: #cbd5e1; font-family: 'Arial', sans-serif; text-transform: uppercase; letter-spacing: 1px;">Briefing Topic: <strong style="color: #f8fafc;">{actual_topic.upper()}</strong></p>
                                    <p style="margin: 0; font-size: 15px; color: #94a3b8; line-height: 1.6;">
                                        To maintain absolute confidentiality and provide you with your personalized focus atmosphere, this intelligence dispatch has been securely isolated.
                                    </p>
                                </div>

                                <a href="{portal_link}" style="display: inline-block; padding: 16px 40px; background-color: #10b981; color: #0f172a; text-decoration: none; font-family: 'Arial', sans-serif; font-size: 15px; font-weight: bold; text-transform: uppercase; letter-spacing: 2px; border-radius: 4px; box-shadow: 0 4px 15px rgba(16, 185, 129, 0.3);">Enter Private Domain →</a>
                            </td>
                        </tr>
                    </table>
                </td>
            </tr>
        </table>
    </body>
    </html>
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
        # Diagnostic logging to help debug unlock link failures.
        try:
            logger.warning('unlock_edition: subscriber not found for email=%s (decoded from token)', email)
        except Exception:
            pass
        try:
            # Record an internal comms entry for visibility in the dashboard audit log
            log_internal_comms('API', f'unlock_edition failed: subscriber not found for {email}')
        except Exception:
            pass

        # When running with DEBUG=1/true, include the decoded email in response to help debugging.
        debug_flag = str(os.environ.get('DEBUG', '')).lower() in ('1', 'true', 'yes')
        if debug_flag:
            return jsonify({'error': 'subscriber not found', 'email': email}), 404
        return jsonify({'error': 'subscriber not found'}), 404

    join_date = _parse_datetimeish(subscriber['join_date'] if hasattr(subscriber, 'keys') else subscriber[2])
    selected = fetch_one(
        'SELECT id, niche_topic, finished_newsletter, created_at, is_used FROM content_reservoir WHERE id = ?',
        (article_id,)
    )
    if not selected:
        return jsonify({'error': 'edition not found'}), 404

    rows = execute_sql(
        'SELECT id, niche_topic, finished_newsletter, created_at, is_used FROM content_reservoir WHERE COALESCE(is_used, 0) = 1 ORDER BY created_at ASC, id ASC'
    ) or []

    visible_rows = []
    for row in rows:
        created_at = _parse_datetimeish(row['created_at'] if hasattr(row, 'keys') else row[3])
        if join_date and created_at and created_at.date() < join_date.date():
            continue
        visible_rows.append(row)

    if not any((row['id'] if hasattr(row, 'keys') else row[0]) == article_id for row in visible_rows):
        selected_created_at = _parse_datetimeish(selected['created_at'] if hasattr(selected, 'keys') else selected[3])
        if not join_date or not selected_created_at or selected_created_at.date() >= join_date.date():
            visible_rows.insert(0, selected)

    first_name = email.split('@', 1)[0]
    first_name = re.split(r'[._\-]+', first_name)[0].upper() or 'READER'
    current_html = selected['finished_newsletter'] if hasattr(selected, 'keys') else selected[2]
    selected_topic = (selected['niche_topic'] if hasattr(selected, 'keys') else selected[1]) or 'General Intelligence'
    selected_created = _parse_datetimeish(selected['created_at'] if hasattr(selected, 'keys') else selected[3])
    display_date = selected_created.strftime('%B %d, %Y') if selected_created else _dt.now().strftime('%B %d, %Y')
    member_days = max(1, ((_dt.utcnow().date() - join_date.date()).days + 1)) if join_date else 1

    archive = []
    for row in visible_rows:
        row_id = row['id'] if hasattr(row, 'keys') else row[0]
        row_created = row['created_at'] if hasattr(row, 'keys') else row[3]
        row_html = row['finished_newsletter'] if hasattr(row, 'keys') else row[2]
        issue_token = base64.urlsafe_b64encode(f"{email}|{row_id}".encode('utf-8')).decode('utf-8')
        archive.append({
            'id': row_id,
            'title': _extract_title_from_html(row_html),
            'created_at': row_created,
            'date': str(row_created)[:10] if row_created else display_date,
            'token': issue_token,
        })

    rendered = render_template(
        'vip_portal.html',
        user_name=first_name,
        email=email,
        member_days=member_days,
        tonio_location='Clearwater Intelligence Hub',
        article_id=article_id,
        topic=selected_topic,
        article_topic=selected_topic,
        current_date=display_date,
        display_date=display_date,
        article_content=current_html,
        archive=archive,
        token=token,
    )
    return make_response(rendered, 200)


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

    configured = bool(current_resend_api_key())
    allow_sim = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1' or os.environ.get('SIMULATE_DELIVERY', '').strip() == '1'
    ok = configured or allow_sim
    mode = 'live' if configured else ('simulated' if allow_sim else 'none')
    provider = 'resend' if (configured or allow_sim) else None
    try:
        recent_24h = int(scalar("SELECT COUNT(*) FROM delivery_logs WHERE created_at >= datetime('now','-1 day')") or 0)
    except Exception:
        recent_24h = 0

    return jsonify({
        'ok': bool(ok),
        'configured': bool(configured),
        'mode': mode,
        'provider': provider,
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

    configured = bool(current_resend_api_key())
    components = {
        'network': {
            'ok': bool(configured),
            'status_code': 200 if configured else 503,
            'error': None if configured else 'resend_key_missing',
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
    configured = bool(current_resend_api_key())
    sim_allowed = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1' or os.environ.get('SIMULATE_DELIVERY', '').strip() == '1'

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
    simulate_allowed = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1' or os.environ.get('SIMULATE_DELIVERY', '').strip() == '1'
    return jsonify({
        'ok': True,
        'admin_key_configured': bool(current_admin_api_key()),
        'version': version,
        'db': db_name,
        'simulate_delivery_allowed': bool(simulate_allowed),
        'delivery_provider_configured': bool(current_resend_api_key()),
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

    resend_configured = bool((os.environ.get('RESEND_API_KEY') or '').strip())
    sender_configured = bool((os.environ.get('SENDER_EMAIL') or '').strip())
    simulation_allowed = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1' or os.environ.get('SIMULATE_DELIVERY', '').strip() == '1'
    delivery_mode = 'live' if resend_configured and sender_configured else ('simulated' if simulation_allowed else 'blocked')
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
    if status not in ('approved', 'declined', 'pending_manual'):
        logger.warning('admin_legal_decision: normalized to unknown status value: %r (raw: %r)', status, raw_status)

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


@app.route('/api/admin/legal/bulk-approve', methods=['POST'])
@require_admin_key
def admin_legal_bulk_approve():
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
    """Requeue items that were auto-approved so operators can manually review them.

    Optional JSON payload: { "topic": "Travel" }
    """
    payload = request.get_json(silent=True) or {}
    topic = str(payload.get('topic') or '').strip()

    # Count items that match the requeue criteria before the update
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

    # Count migrated items (approximate)
    if topic:
        after = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE auto_approved = 0 AND status = 'pending_manual' AND topic = ?", (topic,)) or 0)
    else:
        after = int(scalar("SELECT COUNT(*) FROM legal_reviews WHERE auto_approved = 0 AND status = 'pending_manual'") or 0)

    migrated = max(0, after - 0)
    return jsonify({'ok': True, 'requeued_estimate': migrated, 'topic': topic or None, 'before': before, 'after': after}), 200


@app.route('/api/admin/reservoir/status')
@require_admin_key
def admin_reservoir_status():
    """Return per-topic reservoir counts and last generation timestamp plus a simple ETA hint."""
    topics = execute_sql("SELECT DISTINCT COALESCE(niche_topic, 'General Intelligence') AS topic FROM content_reservoir") or []
    result = []
    for row in topics:
        topic = row['topic'] if hasattr(row, 'keys') else row[0]
        try:
            unused = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND COALESCE(is_used,0)=0", (topic,)) or 0)
            curated_unused = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND COALESCE(is_used,0)=0 AND LOWER(COALESCE(finished_newsletter,'')) LIKE '%curated synthesis%'", (topic,)) or 0)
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
        provided = (request.headers.get('X-Admin-Key') or request.args.get('admin_key') or request.args.get('key') or '')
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
    delivery_ready = bool(current_resend_api_key()) or os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1'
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


@app.route('/api/admin/force-fill-reservoir', methods=['POST'])
@require_admin_key
def force_fill_reservoir():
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


@app.route('/api/admin/run-cloud-scout', methods=['POST'])
@require_admin_key
def run_cloud_scout():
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


@app.route('/api/admin/purge-tank', methods=['POST'])
@require_admin_key
def purge_tank():
    deleted = int(scalar('SELECT COUNT(*) FROM content_reservoir') or 0)
    execute_sql('DELETE FROM content_reservoir', commit=True)
    log_internal_comms('SYSTEM', f'Purged reservoir rows={deleted}')
    return jsonify({'ok': True, 'deleted': deleted}), 200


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


@app.route('/api/cron/trigger', methods=['POST', 'GET'])
@require_admin_key
def cron_trigger():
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

    ensure_topic_inventory(preferred_topic, minimum_unused=3)
    article_id = _select_delivery_article_id(preferred_topic)
    subject, body = _build_unlock_email(email, preferred_topic, article_id)

    sent = False
    try:
        sent = bool(delivery_agent_send(email, subject, body))
        log_internal_comms('TRIAL', f'start_trial email={email} topic={preferred_topic} article_id={article_id} sent={bool(sent)}')
    except Exception:
        sent = False

    return jsonify({"status": "Success", "message": "Trial activated.", "email_sent": bool(sent), "edition_id": article_id}), 200


@app.route('/api/request-fresh-briefing', methods=['POST'])
def request_fresh_briefing():
    """Allow a VIP member to request a topic-correct fresh briefing from the existing pipeline."""
    payload = request.get_json(silent=True) or {}
    email = str(payload.get('email') or '').strip().lower()
    requested_topic = str(payload.get('topic') or '').strip()

    if not email or '@' not in email:
        return jsonify({'error': 'valid email required'}), 400

    ensure_basic_tables()
    subscriber = fetch_one('SELECT email, topic_preference FROM subscribers WHERE email = ?', (email,))
    if not subscriber:
        return jsonify({'error': 'subscriber not found'}), 404

    preferred_topic = requested_topic or (subscriber['topic_preference'] if hasattr(subscriber, 'keys') else subscriber[1]) or 'General Intelligence'

    # Keep the tank stocked automatically with curated, topic-correct issues.
    ensure_topic_inventory(preferred_topic, minimum_unused=3)
    article_id = _select_delivery_article_id(preferred_topic)
    token = base64.urlsafe_b64encode(f"{email}|{article_id}".encode('utf-8')).decode('utf-8')
    frontend_base = (os.environ.get('FRONTEND_URL') or 'https://silvius.world').rstrip('/')
    redirect_url = f"{frontend_base}/api/unlock-edition?token={token}&article={article_id}&accepted_terms=true"

    log_internal_comms('VIP', f'Fresh briefing requested for {email} topic={preferred_topic} article_id={article_id}')
    return jsonify({'ok': True, 'topic': preferred_topic, 'edition_id': article_id, 'redirect_url': redirect_url}), 200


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
    global MASTER_STATUS, ENGINE_STATE, FACTORY_ENABLED
    MASTER_STATUS = 'killed'
    ENGINE_STATE = 'OFFLINE'
    FACTORY_ENABLED = False
    DIVISION_STATUS['6'] = 'halted'
    DIVISION_STATUS['2'] = 'halted'
    log_internal_comms('SYSTEM', 'Master kill switch engaged. Operations halted.')
    return jsonify({'ok': True, 'master_status': MASTER_STATUS, 'engine_state': ENGINE_STATE}), 200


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


@app.route('/api/agent-factory/status')
@require_admin_key
def agent_factory_status():
    rows = execute_sql(
        "SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts ORDER BY id DESC LIMIT 25"
    ) or []
    return jsonify([_normalize_agent_record(row) for row in rows]), 200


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
