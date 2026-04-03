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

def generate_article_batch(topic):
    """
    'First-Class Concierge' Aggregator.
    Builds a premium, single-page briefing document with optional deep extraction
    for richer primary and secondary stories, while still falling back safely to RSS.
    """
    logger.info("⚙️ Engaging First-Class Concierge for: %s", topic)
    topic_lower = (topic or '').lower().strip()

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

    # --- BOT BYPASS: Use requests + spoofed User-Agent to avoid publisher bot protection ---
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
        }
        response = requests.get(target_feed, headers=headers, timeout=15)
        feed = feedparser.parse(response.content)
    except Exception as e:
        logger.warning(f"Spoofed fetch failed for {target_feed}, falling back to standard parser: {e}")
        feed = feedparser.parse(target_feed)

    entries = list(getattr(feed, 'entries', []) or [])

    if not entries:
        safe_topic = str(topic or 'General Intelligence')
        return [f"<div style='padding: 40px; text-align: center;'><p style='color: #94a3b8; font-family: Georgia, serif; font-size: 1.2rem; font-style: italic;'>Awaiting intelligence feeds for {safe_topic}... The secure feed is currently being authenticated.</p></div>"] * 5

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
        """Return (paragraphs, top_image). Attempts deep extraction with newspaper3k, falls back to RSS summary."""
        story_link = (entry.get('link') or '').strip()
        if story_link in _article_cache:
            cached = _article_cache[story_link]
            return cached.get('paras', []), cached.get('top_image', '')

        top_image = ''
        paras = []
        if use_newspaper and Article and story_link and story_link != '#':
            try:
                article = Article(story_link)
                article.download()
                article.parse()
                raw_text = _html.unescape(str(getattr(article, 'text', '') or ''))
                raw_text = raw_text.replace('\r\n', '\n').replace('\r', '\n')
                for chunk in re.split(r'\n{2,}', raw_text):
                    clean_chunk = _normalize_text(chunk)
                    scrubbed_chunk = _scrub_junk_text(clean_chunk, '') if clean_chunk else ''
                    if scrubbed_chunk and len(scrubbed_chunk) >= min_len:
                        paras.append(scrubbed_chunk)
                top_image = getattr(article, 'top_image', '') or ''
                if paras:
                    _article_cache[story_link] = {'paras': paras[:max_paragraphs], 'top_image': top_image}
                    return paras[:max_paragraphs], top_image
            except Exception:
                logger.debug("Deep extraction failed for %s", story_link, exc_info=True)

        # Fallback: chunk the RSS summary into readable paragraphs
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

    def _build_document(lead_index):
        lead = entries[lead_index % len(entries)]
        title = _html.escape(_normalize_text(lead.get('title', 'Primary Dispatch')) or 'Primary Dispatch')
        lead_link = lead.get('link', '#')
        published = lead.get('published') or lead.get('updated') or _dt.now().strftime("%B %d, %Y")
        lead_paragraphs, lead_top_image = _extract_story_paragraphs(lead, max_paragraphs=3, min_len=70, fallback_chars=1000)
        topic_label = _html.escape(str(topic or 'General Intelligence').upper())
        top_image = _mood_image(lead_index + 1)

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
            </div>
            <div style="font-family: 'Inter', sans-serif; text-transform: uppercase; letter-spacing: 3px; color: #10b981; font-size: 0.78rem; margin-bottom: 12px;">Primary Dispatch // {str(published)[:16]}</div>
            <h2 style="font-size: 2.2rem; font-weight: normal; margin-bottom: 20px; color: #f8fafc; border-bottom: 1px solid #334155; padding-bottom: 15px;">{title}</h2>
            {_render_lead(lead_paragraphs)}
    ''']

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


# (file truncated for push brevity)
