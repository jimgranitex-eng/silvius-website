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
            if link == '#':
                continue

            published = entry.get('published') or entry.get('updated') or _dt.now().strftime("%B %d, %Y")

            # Default fallback digest from RSS summary
            raw_summary = entry.get('summary', 'Detailed analysis is available at the source link.')
            clean_summary = re.sub(r'<[^<]+>', '', raw_summary)
            teaser_text = clean_summary[:350] + '...' if len(clean_summary) > 350 else clean_summary
            content_body = teaser_text

            # LEGAL COMPLIANCE: Real Image with Strict Press Attribution Block
            # Prefer the publisher-provided image exposed via Open Graph/newspaper metadata
            # and attach a compact press citation block beneath it to establish proof-of-evidence.
            image_html = ''

            # Keep newspaper pipeline; apply fair-use truncation only and attach publisher image
            if use_newspaper and link and link != '#':
                try:
                    article = Article(link)
                    article.download()
                    article.parse()

                    # 1. ROBUST IMAGE ENGINE WITH LEGAL CITATION
                    # We intentionally prefer curated, faceless B-roll imagery to avoid portrait/copyright risks.
                    # Build a topic-focused, faceless search query for Unsplash featured images.
                    random_seed = random.randint(1, 1000000)
                    safe_topic = (topic_lower or 'general').replace(' ', ',')
                    search_query = f"{safe_topic},aesthetic,minimal,objects,interior,setting"
                    unsplash_img = f"https://source.unsplash.com/featured/800x400/?{quote_plus(search_query)}&sig={random_seed}"

                    top_image = unsplash_img

                    image_html = f'''... (truncated for brevity)''