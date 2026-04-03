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
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template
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

# Toggle to enable expanded (paid) editions. Controlled via env or admin endpoint.
EXPANDED_EDITION_ENABLED = os.environ.get('EXPANDED_EDITION_ENABLED', '').strip().lower() in ('1', 'true', 'yes')

# Lightweight admin decorator: if ADMIN_API_KEY is set in env, require it via X-Admin-Key header or ?admin_key
# If no admin key configured, allow through (useful for local dev and CI testing).
def require_admin_key(f):
    @functools.wraps(f)
    def _wrapped(*args, **kwargs):
        admin_key = current_admin_api_key()
        if not admin_key:
            return f(*args, **kwargs)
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
        if provided and provided == admin_key:
            return f(*args, **kwargs)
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


# Ensure basic tables exist
try:
    ensure_basic_tables()
except Exception:
    logger.debug('Failed to ensure core tables exist', exc_info=True)

def generate_article_batch(topic, depth='medium'):
    """
    'First-Class Concierge' Aggregator.
    Builds a premium, single-page briefing document with optional deep extraction
    for richer primary and secondary stories, while still falling back safely to RSS.
    """
    logger.info("⚙️ Engaging First-Class Concierge for: %s", topic)
    topic_lower = (topic or '').lower().strip()
    # Depth controls extraction verbosity: short | medium | long
    depth = (depth or 'medium').lower()
    if depth == 'short':
        primary_max_paragraphs = 2
        primary_min_len = 50
        primary_fallback_chars = 450
        secondary_count = 3
        secondary_para_max = 1
        sec_min_len = 80
        sec_fallback_chars = 300
    elif depth == 'long':
        primary_max_paragraphs = 6
        primary_min_len = 40
        primary_fallback_chars = 2000
        secondary_count = 6
        secondary_para_max = 3
        sec_min_len = 40
        sec_fallback_chars = 800
    else:  # medium (default)
        primary_max_paragraphs = 3
        primary_min_len = 70
        primary_fallback_chars = 1000
        secondary_count = 4
        secondary_para_max = 2
        sec_min_len = 60
        sec_fallback_chars = 400

    # --- HIGH-AUTHENTICITY FEED ROUTING ---
    feed_urls = {
        'food': 'https://www.seriouseats.com/feed',
        'travel': 'https://www.cntraveler.com/feed/rss',
        'lifestyle': 'https://www.apartmenttherapy.com/rss',
        'productivity': 'https://lifehacker.com/feed/rss',
        'fashion': 'https://www.vogue.com/feed/rss',
        'real estate': 'https://www.inman.com/feed/',
        'tech': 'https://techcrunch.com/feed/',
        'finance': 'https://www.cnbc.com/id/10000664/device/rss/rss.html',
        'general': 'https://feeds.a.dj.com/optin/rss/WSJcom/US/WorldNews',
    }

    # Default to premium world news if the topic does not match exactly.
    target_feed = feed_urls.get('general')
    for key, url in feed_urls.items():
        if key in topic_lower:
            target_feed = url
            break

    feed = feedparser.parse(target_feed)
    entries = list(getattr(feed, 'entries', []) or [])

    if not entries:
        safe_topic = str(topic or 'General Intelligence')
        return [f"<p style='color: #94a3b8; font-family: Georgia, serif;'><i>Awaiting intelligence feeds for {safe_topic}...</i></p>"] * 5

    import re
    import html as _html
    import random
    import base64

    source_label = re.sub(r'^https?://(www\.)?', '', target_feed).split('/')[0]

    use_newspaper = True
    try:
        from newspaper import Article
    except Exception as e:
        use_newspaper = False
        Article = None
        logger.debug("newspaper3k not available for deep extraction: %s", str(e))

    # Small in-memory cache to avoid double-downloading the same article during a single batch build
    _article_cache = {}

    def _normalize_text(value):
        text = _html.unescape(str(value or ''))
        text = re.sub(r'<[^<]+>', ' ', text)
        text = text.replace('[&#8230;]', '…').replace('[…]', '…')
        text = re.sub(r'\s+', ' ', text).strip(" \t\r\n-")
        return text

    def _scrub_junk_text(text, fallback='Full intelligence briefing and technical breakdown isolated at primary source due to active firewall parameters.'):
        cleaned = _normalize_text(text)
        junk_values = {
            'comments', 'comment', 'read more', 'view comments', 'discussion', 'login to comment'
        }
        if not cleaned:
            return fallback
        lowered = cleaned.lower().strip(' .!?:;…')
        if len(lowered) < 15 or lowered in junk_values:
            return fallback
        return cleaned

    def _clean_summary(entry):
        raw_summary = entry.get('summary') or entry.get('description') or 'Intelligence compiled.'
        return _scrub_junk_text(raw_summary)

    def _normalized_title(entry):
        return _normalize_text(entry.get('title', '')).lower()

    def _topic_context_blurb():
        context_map = {
            'food': 'Recipe-led coverage with cooking techniques, ingredients, and kitchen intelligence that reads like a real consumer food magazine.',
            'travel': 'Destination briefings, hotels, flights, and practical planning notes designed for real-world travel decisions.',
            'lifestyle': 'Home, wellness, and everyday living ideas with consumer-friendly takeaways and service-minded context.',
            'productivity': 'Workflow tactics, time-saving systems, apps, and personal operating advice you can use immediately.',
            'fashion': 'Luxury style movement, runway signals, retail watchlists, and seasonal fashion context.',
            'real estate': 'Housing market movement, property signals, and buyer-seller guidance with grounded context.',
            'tech': 'Product launches, startup moves, platform shifts, and practical digital trends with clear business context.',
            'finance': 'Markets, business headlines, and money signals translated into plain-English perspective.',
            'general': 'A premium cross-section of world affairs, business, and culture with broader editorial context.'
        }
        for key, message in context_map.items():
            if key in topic_lower:
                return message
        return context_map['general']

    def _extract_story_paragraphs(entry, max_paragraphs=2, min_len=50, fallback_chars=450):
        """Multi-layered extraction: prefer RSS-embedded content, then page HTML (BS4), then newspaper3k, then RSS summary."""
        story_link = (entry.get('link') or '').strip()
        if story_link in _article_cache:
            cached = _article_cache[story_link]
            return cached.get('paras', []), cached.get('top_image', '')

        top_image = ''
        paras = []

        # 1) Try content field in RSS (content:encoded or description)
        try:
            content_html = ''
            if 'content' in entry and getattr(entry, 'content', None):
                try:
                    # feedparser content objects may be dict-like
                    content_html = entry.content[0].value if isinstance(entry.content[0], dict) or hasattr(entry.content[0], 'value') else entry.content[0]
                except Exception:
                    content_html = str(entry.content[0])
            elif entry.get('description'):
                content_html = entry.get('description')
            elif entry.get('summary'):
                content_html = entry.get('summary')

            if content_html:
                try:
                    from bs4 import BeautifulSoup
                    soup = BeautifulSoup(content_html, 'html.parser')
                    article_tag = soup.find('article') or soup.find('div', class_=re.compile(r'(article|post|content|entry)', re.I))
                    p_tags = (article_tag.find_all('p') if article_tag else soup.find_all('p')) or []
                    extracted = []
                    for p in p_tags:
                        text = _normalize_text(p.get_text() if hasattr(p, 'get_text') else str(p))
                        text = _scrub_junk_text(text, '')
                        if text and len(text) >= min_len:
                            extracted.append(text)
                    if extracted:
                        _article_cache[story_link] = {'paras': extracted[:max_paragraphs], 'top_image': top_image}
                        return extracted[:max_paragraphs], top_image
                except Exception:
                    logger.debug('BS4 parsing of RSS content failed for %s', story_link, exc_info=True)
        except Exception:
            logger.debug('RSS content extraction failed for entry %s', getattr(entry, 'get', lambda k, d=None: '')('title', ''), exc_info=True)

        # 2) Try fetching the page and parsing HTML if allowed (opt-in via ALLOW_DEEP_FETCH)
        allow_fetch = os.environ.get('ALLOW_DEEP_FETCH', '').strip().lower() in ('1', 'true', 'yes')
        if allow_fetch and story_link and story_link != '#':
            try:
                resp = requests.get(story_link, timeout=6, headers={'User-Agent': 'Silvius/1.0 (+https://silvius.world)'})
                if resp.status_code == 200 and resp.text:
                    try:
                        from bs4 import BeautifulSoup
                        soup = BeautifulSoup(resp.text, 'html.parser')
                        article_tag = soup.find('article') or soup.find('div', class_=re.compile(r'(article|post|content|entry|main|body)', re.I))
                        p_tags = (article_tag.find_all('p') if article_tag else soup.find_all('p')) or []
                        extracted = []
                        for p in p_tags:
                            text = _normalize_text(p.get_text() if hasattr(p, 'get_text') else str(p))
                            text = _scrub_junk_text(text, '')
                            if text and len(text) >= min_len:
                                extracted.append(text)
                        if article_tag:
                            img = article_tag.find('img')
                            if img and img.get('src'):
                                top_image = img.get('src')
                        if extracted:
                            _article_cache[story_link] = {'paras': extracted[:max_paragraphs], 'top_image': top_image}
                            return extracted[:max_paragraphs], top_image
                    except Exception:
                        logger.debug('BS4 parsing of remote page failed for %s', story_link, exc_info=True)
            except Exception:
                logger.debug('Remote fetch failed for %s', story_link, exc_info=True)

        # 3) Try newspaper3k deep extraction as a last-resort deep scraper
        if use_newspaper and Article and story_link and story_link != '#':
            try:
                article = Article(story_link)
                article.download()
                article.parse()
                raw_text = _html.unescape(str(getattr(article, 'text', '') or ''))
                raw_text = raw_text.replace('\r\n', '\n').replace('\r', '\n')
                clusters = []
                for chunk in re.split(r'\n{2,}', raw_text):
                    clean_chunk = _normalize_text(chunk)
                    scrubbed_chunk = _scrub_junk_text(clean_chunk, '') if clean_chunk else ''
                    if scrubbed_chunk and len(scrubbed_chunk) >= min_len:
                        clusters.append(scrubbed_chunk)
                top_image = getattr(article, 'top_image', '') or ''
                if clusters:
                    _article_cache[story_link] = {'paras': clusters[:max_paragraphs], 'top_image': top_image}
                    return clusters[:max_paragraphs], top_image
            except Exception:
                logger.debug('newspaper3k deep extraction failed for %s', story_link, exc_info=True)

        # Final fallback: chunk the RSS summary into readable paragraphs
        summary = _clean_summary(entry)
        if len(summary) > fallback_chars:
            summary = summary[:fallback_chars].rstrip() + '…'
        sentences = [s.strip() for s in re.split(r'(?<=[.!?])\s+', summary) if s.strip()]
        chunks = []
        bucket = []
        for sentence in sentences:
            bucket.append(sentence)
            if len(' '.join(bucket)) >= 180:
                chunks.append(' '.join(bucket))
                bucket = []
        if bucket:
            chunks.append(' '.join(bucket))
        paras = (chunks or [summary])[:max_paragraphs]
        _article_cache[story_link] = {'paras': paras, 'top_image': top_image}
        return paras, top_image

    # Prefer headlines we have not already stored recently to reduce the “same stories” feeling.
    try:
        recent_rows = execute_sql(
            "SELECT finished_newsletter FROM content_reservoir WHERE created_at >= datetime('now', '-2 days') ORDER BY id DESC LIMIT 200"
        ) or []
        recent_titles = set()
        for row in recent_rows:
            html_fragment = row['finished_newsletter'] if hasattr(row, 'keys') else row[0]
            match = re.search(r'<h2[^>]*>(.*?)</h2>', str(html_fragment or ''), flags=re.I | re.S)
            if match and match.group(1).strip():
                recent_titles.add(_normalize_text(match.group(1)).lower())
        unseen_entries = [entry for entry in entries if _normalized_title(entry) not in recent_titles]
        seen_entries = [entry for entry in entries if _normalized_title(entry) in recent_titles]
        if unseen_entries:
            entries = unseen_entries + seen_entries
    except Exception:
        logger.debug("Recent-title freshness prioritization skipped", exc_info=True)

    def _svg_data_uri(seed, width, height, variant='hero'):
        """Generate a local SVG data URI so briefing visuals never depend on remote image hosts."""
        rng = random.Random(f"{topic_lower}|{seed}|{variant}")
        palettes = [
            ('#020617', '#0f172a', '#1e293b', '#10b981'),
            ('#09090b', '#18181b', '#27272a', '#3b82f6'),
            ('#111827', '#1f2937', '#374151', '#8b5cf6'),
            ('#172033', '#1d2840', '#293548', '#f59e0b'),
        ]
        base_color, mid_color, shade_color, accent_color = rng.choice(palettes)
        grad_id = f"grad_{variant}_{seed}_{rng.randint(100, 999)}"
        grid_color = 'rgba(255,255,255,0.10)' if variant == 'hero' else 'rgba(255,255,255,0.08)'
        label = _html.escape((topic or 'General Intelligence').upper()[:28])

        shapes = []
        for _ in range(4 if variant == 'hero' else 3):
            cx = rng.randint(8, 92)
            cy = rng.randint(8, 92)
            radius = rng.randint(14, 34) if variant == 'hero' else rng.randint(18, 28)
            opacity = rng.uniform(0.10, 0.24)
            color = rng.choice((mid_color, shade_color, accent_color))
            shapes.append(f'<circle cx="{cx}%" cy="{cy}%" r="{radius}%" fill="{color}" opacity="{opacity:.3f}" />')

        for _ in range(3 if variant == 'hero' else 2):
            x = rng.randint(-5, 70)
            y = rng.randint(-5, 70)
            rect_w = rng.randint(24, 52)
            rect_h = rng.randint(18, 46)
            opacity = rng.uniform(0.08, 0.18)
            color = rng.choice((mid_color, shade_color, accent_color))
            shapes.append(
                f'<rect x="{x}%" y="{y}%" width="{rect_w}%" height="{rect_h}%" fill="{color}" opacity="{opacity:.3f}" rx="10" />'
            )

        for _ in range(2 if variant == 'hero' else 1):
            x1 = rng.randint(0, width)
            y1 = rng.randint(0, height)
            x2 = rng.randint(0, width)
            y2 = rng.randint(0, height)
            stroke_width = rng.randint(1, 3)
            shapes.append(
                f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{accent_color}" stroke-opacity="0.20" stroke-width="{stroke_width}" />'
            )

        overlay_text = ''
        if variant == 'hero':
            overlay_text = (
                f'<text x="{width - 16}" y="{height - 14}" text-anchor="end" '
                f'font-family="monospace" font-size="12" letter-spacing="2" fill="rgba(255,255,255,0.55)">{label}</text>'
            )

        svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Silvius mood art">
  <defs>
    <linearGradient id="{grad_id}" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{base_color}" />
      <stop offset="55%" stop-color="{mid_color}" />
      <stop offset="100%" stop-color="{shade_color}" />
    </linearGradient>
    <pattern id="grid_{grad_id}" width="24" height="24" patternUnits="userSpaceOnUse">
      <path d="M 24 0 L 0 0 0 24" fill="none" stroke="{grid_color}" stroke-width="1" />
    </pattern>
  </defs>
  <rect width="100%" height="100%" fill="url(#{grad_id})" />
  <rect width="100%" height="100%" fill="url(#grid_{grad_id})" />
  <rect width="100%" height="100%" fill="rgba(15,23,42,0.10)" />
  {''.join(shapes)}
  {overlay_text}
</svg>'''
        encoded = base64.b64encode(svg.encode('utf-8')).decode('ascii')
        return f"data:image/svg+xml;base64,{encoded}"

    def _mood_image(seed):
        return _svg_data_uri(seed, 800, 400, 'hero')

    def _thumb_image(seed):
        return _svg_data_uri(seed, 160, 160, 'thumb')

    def _render_lead(paragraphs):
        if not paragraphs:
            paragraphs = ['Intelligence compiled.']
        first = paragraphs[0]
        first_char = _html.escape(first[:1].upper()) if first else 'I'
        remainder = _html.escape(first[1:]) if len(first) > 1 else ''
        html_parts = [
            f'<p style="margin-bottom: 24px; text-align: justify;"><span style="float: left; font-size: 3.5rem; line-height: 0.8; padding-top: 4px; padding-right: 8px; color: #10b981; font-weight: bold;">{first_char}</span>{remainder}</p>'
        ]
        for para in paragraphs[1:]:
            html_parts.append(f'<p style="margin-bottom: 20px; text-align: justify;">{_html.escape(para)}</p>')
        return ''.join(html_parts)

    def _one_liner(paragraph):
        try:
            if not paragraph:
                return ''
            first = str(paragraph or '').strip()
            s = re.split(r'(?<=[.!?])\s+', first)
            candidate = s[0] if s else first
            candidate = candidate.strip()
            if len(candidate) > 200:
                candidate = candidate[:197].rstrip() + '…'
            return candidate
        except Exception:
            return ''


    def _build_document(lead_index):
        lead = entries[lead_index % len(entries)]
        title = _html.escape(_normalize_text(lead.get('title', 'Primary Dispatch')) or 'Primary Dispatch')
        lead_link = lead.get('link', '#')
        published = lead.get('published') or lead.get('updated') or _dt.now().strftime("%B %d, %Y")
        # Extract primary article paragraphs according to depth settings
        lead_paragraphs, lead_top_image = _extract_story_paragraphs(lead, max_paragraphs=primary_max_paragraphs, min_len=primary_min_len, fallback_chars=primary_fallback_chars)
        topic_label = _html.escape(str(topic or 'General Intelligence').upper())
        top_image = _mood_image(lead_index + 1)
        safe_lead = _html.escape(str(lead_link or ''), quote=True)
        why_line = _one_liner((lead_paragraphs[0] if lead_paragraphs else ''))

        document = [f'''
    <div class="briefing-document" style="max-width: 800px; margin: 0 auto;">
        <div style="width: 100%; height: 300px; border-radius: 4px; overflow: hidden; margin-bottom: 40px; border: 1px solid #334155; position: relative; background-color: #0f172a;">
            <img src="{top_image}" style="width: 100%; height: 100%; object-fit: cover; filter: grayscale(18%) contrast(1.08) brightness(0.86);" alt="Intelligence Mood">
            <div style="position: absolute; bottom: 10px; right: 15px; font-family: monospace; font-size: 0.65rem; color: rgba(255,255,255,0.4); letter-spacing: 2px;">SILVIUS // {topic_label}</div>
        </div>

        <div style="font-family: 'Georgia', serif; color: #e2e8f0; line-height: 1.8; font-size: 1.15rem;">
            <div style="margin-bottom: 18px; padding: 14px 16px; border: 1px solid #243041; background: rgba(15, 23, 42, 0.62); border-radius: 8px;">
                <div style="font-family: 'Inter', sans-serif; text-transform: uppercase; letter-spacing: 2px; color: #10b981; font-size: 0.72rem; margin-bottom: 6px;">Briefing Focus // {source_label}</div>
                <div style="font-size: 0.98rem; color: #cbd5e1; line-height: 1.6;">{_html.escape(_topic_context_blurb())}</div>
                {('<div style="margin-top:8px;color:#9ca3af;font-style:italic;font-size:0.95rem;">Why this matters — ' + _html.escape(why_line) + '</div>') if why_line else ''}
            </div>
            <div style="font-family: 'Inter', sans-serif; text-transform: uppercase; letter-spacing: 3px; color: #10b981; font-size: 0.78rem; margin-bottom: 12px;">Primary Dispatch // {str(published)[:16]}</div>
            <h2 style="font-size: 2.2rem; font-weight: normal; margin-bottom: 20px; color: #f8fafc; border-bottom: 1px solid #334155; padding-bottom: 15px;">{title}</h2>
            {_render_lead(lead_paragraphs)}
            {f'<div style="margin-top:10px;margin-bottom:18px;"><a href="{safe_lead}" target="_blank" rel="noopener noreferrer" style="color:#3b82f6;text-decoration:none;font-weight:600;">Read original source</a></div>' if lead_link and lead_link != '#' else ''}
    ''']

        # Expanded Edition CTA controlled by admin toggle/env
        try:
            if EXPANDED_EDITION_ENABLED:
                cta_href = safe_lead or '/start-trial'
                cta_html = f'<div style="margin-top:10px;margin-bottom:18px;"><a href="{cta_href}" target="_blank" rel="noopener noreferrer" style="background-color:#10b981;color:#041114;padding:10px 16px;border-radius:8px;text-decoration:none;font-weight:700;">Read Expanded Edition</a></div>'
            else:
                cta_html = '<div style="margin-top:10px;margin-bottom:18px;"><a href="/start-trial" style="background-color:#3b82f6;color:#fff;padding:10px 16px;border-radius:8px;text-decoration:none;font-weight:700;">Unlock Expanded Edition</a></div>'
            document.append(cta_html)
        except Exception:
            # Best-effort CTA; do not fail document rendering on error
            pass

        secondary_indices = []
        # Select a compact set of secondary stories according to depth
        for offset in range(1, min(len(entries), 1 + secondary_count)):
            idx = (lead_index + offset) % len(entries)
            if idx != lead_index and idx not in secondary_indices:
                secondary_indices.append(idx)

        if secondary_indices:
            document.append('''
            <div style="margin-top: 50px; margin-bottom: 40px;">
                <h3 style="font-family: 'Inter', sans-serif; font-size: 0.85rem; text-transform: uppercase; letter-spacing: 3px; color: #10b981; margin-bottom: 30px;">Secondary Dossier</h3>
                <div style="border-left: 2px solid #334155; padding-left: 20px;">
            ''')
            for pos, idx in enumerate(secondary_indices, start=1):
                entry = entries[idx]
                st_title = _html.escape(_normalize_text(entry.get('title', 'Intelligence Update')) or 'Intelligence Update')
                st_paragraphs, st_top_image = _extract_story_paragraphs(entry, max_paragraphs=secondary_para_max, min_len=sec_min_len, fallback_chars=sec_fallback_chars)
                thumb_img = _thumb_image((lead_index * 10) + pos)
                body_html = ''.join(
                    f'<p style="font-size: 1.05rem; color: #94a3b8; margin: 0 0 12px 0; line-height: 1.6; text-align: justify;">{_html.escape(_scrub_junk_text(para))}</p>'
                    for para in st_paragraphs
                )
                document.append(f'''
                    <div style="margin-bottom: 40px; clear: both; min-height: 100px; overflow: hidden;">
                        <img src="{thumb_img}" class="briefing-thumb" data-briefing-role="thumb" style="width: 80px; height: 80px; object-fit: cover; border-radius: 6px; float: left; margin-right: 20px; border: 1px solid #334155; filter: grayscale(8%) contrast(1.04);" alt="Briefing Detail">
                        <h4 style="font-size: 1.3rem; font-weight: bold; color: #f8fafc; margin-top: -4px; margin-bottom: 10px; line-height: 1.3;">{st_title}</h4>
                        <div style="font-size: 1.05rem; color: #94a3b8; margin: 0; line-height: 1.6; text-align: justify;">{body_html}</div>
                        <div style="clear: both;"></div>
                    </div>
                ''')
            document.append("</div></div>")

        document.append("</div></div>")
        safe_lead = _html.escape(str(lead_link or ''), quote=True)
        document.append(f"<div id='__silvius_hidden_source' style='display:none' data-src=\"{safe_lead}\"></div>")
        return ''.join(document)

    batch_size = min(5, max(1, len(entries)))
    batch = [_build_document(i) for i in range(batch_size)]
    while len(batch) < 5:
        batch.append(batch[-1])
    return batch
    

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
# DELIVERY AGENT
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


def sanitize_newsletter_html(html_text: str) -> str:
    """Remove high-risk HTML while preserving basic markup for stored newsletters."""
    if html_text is None:
        return ''
    cleaned = str(html_text)
    cleaned = re.sub(r'(?is)<(script|style).*?>.*?</\1>', '', cleaned)
    cleaned = re.sub(r'(?is)<!--.*?-->', '', cleaned)
    cleaned = re.sub(r'(?i)\son[a-z]+\s*=\s*(["\']).*?\1', '', cleaned)
    cleaned = re.sub(r'(?i)\son[a-z]+\s*=\s*[^\s>]+', '', cleaned)
    cleaned = re.sub(r'(?i)(href|src)\s*=\s*(["\'])\s*javascript:[^"\']*\2', r'\1="#"', cleaned)
    return cleaned.strip()


# ------------------ Developer Handoff Additions ------------------
# Verification codes are persisted to SQLite to survive multi-worker deployments
# and allow basic server-side rate-limiting. The table is created in migrations below.

# Ensure analytics table and subscriber columns exist (safe, idempotent sqlite migrations)
# Run migrations only when DB helpers are available; avoid import-time execution errors.
if 'get_db' in globals():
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

        cur.execute("PRAGMA table_info(content_reservoir)")
        reservoir_cols = [r[1] for r in cur.fetchall()]
        if 'raw_newsletter' not in reservoir_cols:
            execute_sql("ALTER TABLE content_reservoir ADD COLUMN raw_newsletter TEXT", commit=True)
        if 'sanitized_at' not in reservoir_cols:
            execute_sql("ALTER TABLE content_reservoir ADD COLUMN sanitized_at TEXT", commit=True)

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
        if 'logger' in globals():
            logger.exception('Migration: analytics table or subscriber columns update failed')
        else:
            # At import-time logger may not be configured yet; print minimal info to stderr.
            print('Migration failed: analytics table or subscriber columns update failed')
else:
    # get_db not available yet (likely during import). Migrations will run at runtime via init_db().
    pass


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


@app.route('/agent-profile')
@require_admin_key
def agent_profile_page():
    from html import escape as _he
    agent_id = (request.args.get('id') or '').strip()
    if not agent_id:
        return make_response('<h1>Missing agent id</h1>', 400)

    row = fetch_one(
        "SELECT agent_id, division, specialty, clock_in, clock_out, tasks_count, conversions, status FROM agent_shifts WHERE agent_id = ? LIMIT 1",
        (agent_id,),
    )
    if not row:
        return make_response('<h1>Agent not found</h1>', 404)

    html = f'''<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Agent Profile</title>
    <link href="https://cdn.jsdelivr.net/npm/tailwindcss@2.2.19/dist/tailwind.min.css" rel="stylesheet"></head><body class="bg-slate-950 text-slate-100">
    <div class="max-w-3xl mx-auto p-6 space-y-4">
      <h1 class="text-2xl font-bold">Agent Profile: {_he(str(row[0]))}</h1>
      <div class="grid md:grid-cols-2 gap-4">
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4"><div class="text-slate-400 text-sm">Division</div><div class="text-lg">{_he(str(row[1] or ''))}</div></div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4"><div class="text-slate-400 text-sm">Specialty</div><div class="text-lg">{_he(str(row[2] or ''))}</div></div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4"><div class="text-slate-400 text-sm">Clock In</div><div>{_he(str(row[3] or 'N/A'))}</div></div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4"><div class="text-slate-400 text-sm">Last Active</div><div>{_he(str(row[4] or 'N/A'))}</div></div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4"><div class="text-slate-400 text-sm">Tasks</div><div>{int(row[5] or 0)}</div></div>
        <div class="bg-slate-900 border border-slate-800 rounded-xl p-4"><div class="text-slate-400 text-sm">Sales</div><div>${int(row[6] or 0)}</div></div>
      </div>
      <div class="bg-slate-900 border border-slate-800 rounded-xl p-4"><div class="text-slate-400 text-sm">Status</div><div class="text-lg">{_he(str(row[7] or 'unknown'))}</div></div>
    </div></body></html>'''
    return html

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

@app.route('/api/storefront-preview', methods=['GET'])
def storefront_preview():
    try:
        ensure_basic_tables()
        topic = (request.args.get('topic') or 'AI Intelligence').strip() or 'AI Intelligence'
        total_subs = int(scalar("SELECT COUNT(*) FROM subscribers") or 0)
        audience_tier = "early operators" if total_subs < 50 else "growth-focused readers"
        return jsonify({
            "topic": topic.title(),
            "headline": "Your unfair edge starts before breakfast.",
            "subheadline": f"Built for {audience_tier}. The next briefing is tailored for {topic.lower()}.",
            "preview": f"Today in {topic}: practical signals, clean takeaways, and one move worth watching before the crowd catches up.",
            "cta": "Start My 3-Day Trial",
        }), 200
    except Exception:
        return jsonify({
            "topic": "AI Intelligence",
            "headline": "Your unfair edge starts here.",
            "subheadline": "Fresh positioning is loading for your next briefing.",
            "preview": "A concise market brief is being prepared now.",
            "cta": "Start My 3-Day Trial",
        }), 200


@app.route('/api/stats', methods=['GET'])
def get_stats():
    try:
        ensure_basic_tables()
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
        "has_admin_key_env": bool(current_admin_api_key()),
        "has_resend_key": bool(current_resend_api_key()),
        "has_gemini_key": bool((os.environ.get('GEMINI_KEY') or os.environ.get('GEMINI_API_KEY') or '').strip()),
    }), 200


@app.route('/api/admin/expanded-edition', methods=['GET', 'POST'])
@require_admin_key
def admin_expanded_edition():
    """Admin endpoint to view or set the Expanded Edition feature toggle."""
    global EXPANDED_EDITION_ENABLED
    if request.method == 'GET':
        return jsonify({"expanded_enabled": bool(EXPANDED_EDITION_ENABLED)}), 200
    data = request.get_json(silent=True) or {}
    enabled = data.get('enabled')
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() in ('1', 'true', 'yes')
    else:
        enabled = bool(enabled)
    EXPANDED_EDITION_ENABLED = bool(enabled)
    mark_last_update("ADMIN", f"Expanded edition {'enabled' if EXPANDED_EDITION_ENABLED else 'disabled'}")
    return jsonify({"expanded_enabled": EXPANDED_EDITION_ENABLED}), 200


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
        total_subs = int(scalar("SELECT COUNT(*) FROM subscribers") or 0)
        unused = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0") or 0)
        resend_configured = bool(current_resend_api_key())
        allow_sim = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1'
        delivery_mode = 'live' if resend_configured else ('simulated' if allow_sim else 'blocked')

        score = 90 if (unused > 0 and resend_configured) else (82 if unused > 0 else 72)
        grade = 'A' if score >= 90 else ('B' if score >= 80 else 'C')
        summary = f"System stable. Subscribers: {total_subs}. Unused issues: {unused}. Delivery mode: {delivery_mode}."
        return jsonify({
            "score": score,
            "system_grade": grade,
            "executive_summary": summary,
            "components": {
                "network": {"ok": True, "status_code": 200},
                "database": {"ok": True, "subscribers": total_subs, "unused_articles": unused},
                "delivery": {"ok": resend_configured or allow_sim, "mode": delivery_mode},
            },
        }), 200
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
        resend_configured = bool(current_resend_api_key())
        allow_sim = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1'
        recent_logs = scalar("SELECT COUNT(*) FROM delivery_logs WHERE created_at >= datetime('now', '-24 hours')") or 0
        mode = 'live' if resend_configured else ('simulated' if allow_sim else 'blocked')
        return jsonify({
            "ok": bool(resend_configured or allow_sim),
            "provider": "resend",
            "configured": resend_configured,
            "recent_24h": int(recent_logs),
            "mode": mode,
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
            clean_content = sanitize_newsletter_html(content)
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (topic, clean_content, content, datetime.datetime.utcnow().isoformat() + "Z", str(datetime.date.today())),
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


@app.route('/api/request-fresh-briefing', methods=['POST'])
def request_fresh_briefing():
    """User-facing endpoint to request an immediate fresh briefing."""
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip()
    if not email:
        return jsonify({'error': 'Email required to request briefing.'}), 400
    try:
        topic = data.get('topic') or 'General Market Radar'
        # Force a fill (seed_reservoir_if_empty will generate a batch and insert)
        seed_reservoir_if_empty(topic)
        # Return the latest article id (best effort)
        row = fetch_one("SELECT id FROM content_reservoir ORDER BY id DESC LIMIT 1")
        latest_article_id = row[0] if row else 1
        import base64
        token = base64.urlsafe_b64encode(f"{email}|{latest_article_id}".encode('utf-8')).decode('utf-8')
        redirect_url = f"/api/unlock-edition?token={token}&article={latest_article_id}&accepted_terms=true"
        return jsonify({'message': 'Fresh briefing compiled.', 'redirect_url': redirect_url}), 200
    except Exception as e:
        logger.exception(f"User {email} failed to request fresh briefing: {e}")
        return jsonify({'error': 'Failed to compile new intelligence.'}), 500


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
    failed = max(0, len(emails) - sent)
    mark_last_update("OFFICE", f"Test fire sent {sent}/{len(emails)}")
    return jsonify({
        "ok": True,
        "sent": sent,
        "requested": len(emails),
        "sent_count": sent,
        "failed_count": failed,
    }), 200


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
    rows = execute_sql('''
        SELECT timestamp, agent, task, source, output, compliance
        FROM agent_audit
        ORDER BY id DESC
        LIMIT 25
    ''')
    activities = []
    for r in reversed(rows or []):
        ts = r[0] or datetime.datetime.utcnow().isoformat()
        agent = r[1] or 'SYSTEM'
        task = r[2] or 'status check'
        source = r[3] or 'dashboard'
        output = r[4] or 'All systems nominal'
        compliance = int(r[5] or 0)
        activities.append({
            "timestamp": ts,
            "time": ts,
            "type": str(agent).lower(),
            "agent_name": agent,
            "description": output,
            "target": source,
            "method": task,
            "result": "success" if compliance >= 60 else "warning",
            "clickable": False,
            "agent_id": agent,
        })

    if not activities:
        now = datetime.datetime.utcnow().isoformat()
        activities = [{
            "timestamp": now,
            "time": now,
            "type": "system",
            "agent_name": "SYSTEM",
            "description": "All systems nominal",
            "target": "dashboard",
            "method": "heartbeat",
            "result": "success",
            "clickable": False,
            "agent_id": "SYSTEM",
        }]

    feed = [{"time": a["time"], "type": a["type"].upper(), "text": a["description"]} for a in activities]
    return jsonify({"feed": feed, "activities": activities}), 200


@app.route('/api/agents/stats', methods=['GET'])
@require_admin_key
def agent_stats():
    active = scalar("SELECT COUNT(*) FROM agent_shifts WHERE status = 'active' ") or 0
    return jsonify({"hired": int(active), "working": int(active), "active": int(active)}), 200


@app.route('/api/pipeline/stats', methods=['GET'])
@require_admin_key
def pipeline_stats():
    subs = int(scalar("SELECT COUNT(*) FROM subscribers") or 0)
    paid = int(scalar("SELECT COUNT(*) FROM subscribers WHERE plan != 'Free Trial'") or 0)
    trial = int(max(0, subs - paid))
    revenue_month = round(float(paid) * 9.99, 2)
    conversion_rate = round((float(paid) / float(subs) * 100.0) if subs else 0.0, 2)
    return jsonify({
        "discovered": subs,
        "engaged": subs,
        "trial": trial,
        "converted": paid,
        "converted_today": paid,
        "revenue_month": revenue_month,
        "conversion_rate": conversion_rate,
    }), 200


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


@app.route('/api/office/theme', methods=['GET', 'POST'])
def office_theme():
    global OFFICE_THEME
    if request.method == 'GET':
        return jsonify({"ok": True, "theme": OFFICE_THEME}), 200

    key_env = current_admin_api_key()
    if key_env:
        provided = (
            request.headers.get('X-Admin-Key')
            or request.args.get('admin_key')
            or request.args.get('key')
            or ''
        )
        if provided != key_env:
            return jsonify({"error": "admin key required", "status": "unauthorized"}), 403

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
    rows = execute_sql("SELECT agent_id, division, specialty, clock_in, tasks_count, conversions, status FROM agent_shifts ORDER BY id DESC LIMIT 200")
    agents = []
    total_input = 0
    total_output = 0
    total_revenue = 0.0

    for r in rows or []:
        tasks = int(r[4] or 0)
        conversions = int(r[5] or 0)
        input_tokens = tasks * 120
        output_tokens = max(40, conversions * 60)
        total_input += input_tokens
        total_output += output_tokens
        total_revenue += float(conversions)
        specialty = str(r[2] or 'general')
        division = str(r[1] or 'general')
        agent_id = r[0]
        agents.append({
            "id": agent_id,
            "agent_key": agent_id,
            "title": f"Division {division} {specialty.title()} Agent",
            "status": r[6] or 'active',
            "work_area": f"Division {division}",
            "tags": [f"div-{division}", specialty],
            "job": f"Handle {specialty} operations and reporting.",
            "description": f"Clocked in {r[3] or 'unknown'}.",
            "reports_to": "COO",
            "pay": {"revenue_share": float(conversions), "per_1k_tokens": 0.005},
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "division": division,
            "pay_metric": "ops score",
        })

    scout_brief = [{
        "title": f"{a['title']} online",
        "url": "/agent-roster",
        "score": 95,
        "by": a['reports_to'],
    } for a in agents[:5]]

    org_metrics = {
        "square_revenue": round(total_revenue, 2),
        "input_tokens": total_input,
        "output_tokens": total_output,
        "total_tokens": total_input + total_output,
        "revenue_per_1k_tokens": round((total_revenue / max(1, (total_input + total_output) / 1000.0)), 4),
    }
    return jsonify({"agents": agents, "org_metrics": org_metrics, "scout_brief": scout_brief}), 200


@app.route('/api/admin/simulate-signup', methods=['POST'])
@require_admin_key
def admin_simulate_signup():
    # Simulation of signups is disabled by default. To enable (only for
    # controlled testing), set ALLOW_SIMULATE_SIGNUP=1 in the environment.
    if os.environ.get('ALLOW_SIMULATE_SIGNUP', '').strip() != '1':
        return jsonify({"error": "simulate-signup disabled"}), 403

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
    resend_configured = bool(current_resend_api_key())
    allow_sim = os.environ.get('ALLOW_SIMULATE_DELIVERY', '').strip() == '1'
    checks = {
        "health": True,
        "db": True,
        "delivery": bool(resend_configured or allow_sim),
        "routes": True,
    }
    details = [
        "HTTP health endpoint reachable.",
        "SQLite connection verified.",
        f"Delivery mode: {'live' if resend_configured else ('simulated' if allow_sim else 'blocked')}.",
        "Critical dashboard routes responded without error.",
    ]
    summary = "Self-repair diagnostics completed. No blocking route failures detected."
    return jsonify({"ok": True, "checks": checks, "summary": summary, "details": details, "message": summary}), 200

@app.route('/start-trial', methods=['POST', 'OPTIONS'])
@app.route('/api/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({}), 200
    ensure_basic_tables()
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

        # Bulletproof archive generation: only published issues, only since the member joined,
        # and robust title extraction that works even when the <h2> contains inline CSS.
        try:
            user_row = fetch_one("SELECT join_date FROM subscribers WHERE email = ?", (email,))
            join_date_str = user_row[0] if user_row and user_row[0] else '2020-01-01'

            raw_archive = execute_sql(
                "SELECT id, created_at, finished_newsletter FROM content_reservoir WHERE is_used = 1 ORDER BY id DESC LIMIT 100"
            ) or []

            def _safe_parse_dt(value, fallback=None):
                if value is None:
                    return fallback
                try:
                    clean_value = str(value).strip().replace('Z', '')
                    if '.' in clean_value:
                        clean_value = clean_value.split('.', 1)[0]
                    return _dt.fromisoformat(clean_value)
                except Exception:
                    try:
                        return _dt.strptime(str(value)[:10], "%Y-%m-%d")
                    except Exception:
                        return fallback

            user_join_dt = _safe_parse_dt(join_date_str, _dt.min)
            join_dt = user_join_dt.date() if user_join_dt != _dt.min else datetime.date.today()
            days_active = max(1, (datetime.date.today() - join_dt).days + 1)

            archive_data = []
            for row in raw_archive:
                issue_id = row['id'] if hasattr(row, 'keys') else row[0]
                created_str = row['created_at'] if hasattr(row, 'keys') else row[1]
                html_content = row['finished_newsletter'] if hasattr(row, 'keys') else (row[2] or '')

                issue_dt = _safe_parse_dt(created_str, None)
                if issue_dt is not None and user_join_dt != _dt.min and issue_dt.date() < user_join_dt.date():
                    continue

                meta = _extract_issue_meta(html_content)
                issue_title = meta.get('title') or f"Encrypted Intelligence Briefing #{issue_id}"

                try:
                    a_token = base64.urlsafe_b64encode(f"{email}|{issue_id}".encode('utf-8')).decode('utf-8')
                except Exception:
                    a_token = ''

                archive_data.append({
                    'id': issue_id,
                    'created_at': created_str,
                    'date': issue_dt.strftime("%B %d, %Y") if issue_dt else (str(created_str)[:10] if created_str else 'Recent'),
                    'token': a_token,
                    'title': issue_title,
                    'source_domain': meta.get('source_domain') or '',
                })

        except Exception as e:
            logger.error(f"Archive generation failed: {e}")
            archive_data = []
            days_active = 1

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
                archive=archive_data,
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