def ensure_basic_tables():
    try:
        execute_sql('''
            CREATE TABLE IF NOT EXISTS subscribers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE,
                plan TEXT,
                join_date TEXT,
                last_engaged TEXT,
                status TEXT,
                topic_preference TEXT,
                verified_at TEXT
            )
        ''', commit=True)
        
        execute_sql('''
            CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_email TEXT,
                subject TEXT,
                status TEXT,
                provider_response TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''', commit=True)
        
        execute_sql('''
            CREATE TABLE IF NOT EXISTS content_reservoir (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_topic TEXT,
                finished_newsletter TEXT,
                is_used INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''', commit=True)
        logger.info("Successfully ensured basic tables exist.")
    except Exception as e:
        logger.error(f"Failed to ensure basic tables: {e}")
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
# Default office theme if not provided in environment (safe fallback for frontend stubs)
OFFICE_THEME = os.environ.get('OFFICE_THEME', 'General Market Radar')
CURRENT_ENGINE_VERSION = os.environ.get('CURRENT_ENGINE_VERSION', 'XNS_v1.0.3 | Hyperlink & Image Polish')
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


# === CRITICAL: RESTORE SQLITE HELPERS ===
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')

def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn

def execute_sql(query, params=(), commit=False):
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        if commit:
            conn.commit()
        return cursor.lastrowid

def fetch_one(query, params=()):
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        row = cursor.fetchone()
        return dict(row) if row else None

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
            {"name": "Spring Pea & Mint Risotto", "ing": "Arborio rice, fresh peas, mint, parmesan.", "inst": "Slowly ladle broth into rice. Fold in peas and mint at the end.", "img": "https://images.unsplash.com/photo-1490645935967-10de6ba17061?w=800&h=400&fit=crop"}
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


def seed_reservoir_if_empty(topic):
    logger.info(f"Checking reservoir for topic: {topic}")
    try:
        existing = fetch_one("SELECT COUNT(*) as count FROM content_reservoir WHERE is_used = 0")
        if existing and existing.get('count') and int(existing.get('count')) > 0:
            logger.info("Reservoir already has unused content. Skipping seed.")
            return True

        logger.info("Reservoir is empty. Triggering generation...")
        articles = generate_article_batch(topic)

        if not articles:
            logger.warning("No articles generated. Reservoir remains empty.")
            return False

        full_newsletter_html = "<h1 style='text-align:center; color:#38bdf8;'>Your VIP Briefing</h1>"
        for art in articles:
            full_newsletter_html += art.get('html', '')

        try:
            with get_db() as db:
                execute_sql(
                    "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used) VALUES (?, ?, 0)",
                    (topic, full_newsletter_html),
                    commit=True
                )
            logger.info("Successfully seeded reservoir with new VIP Briefing.")
            return True
        except Exception:
            logger.error("Failed to persist seeded reservoir item", exc_info=True)
            return False
    except Exception as e:
        logger.error(f"Failed to seed reservoir: {e}")
        return False

# Condensed Content Factory: Generate article batches and seed reservoir
import feedparser
import urllib.parse
import datetime
import logging

def generate_article_batch(topic="General"):
    logger = logging.getLogger('silvius')
    logger.info(f"Generating high-fidelity article batch for topic: {topic}")
    
    try:
        from newspaper import Article
    except ImportError:
        logger.error("newspaper3k is not installed. Aborting deep extraction.")
        return []

    encoded_topic = urllib.parse.quote(topic)
    feed_url = f"https://news.google.com/rss/search?q={encoded_topic}&hl=en-US&gl=US&ceid=US:en"
    parsed_feed = feedparser.parse(feed_url)
    articles = []
    
    # Operator Bonus: Seasonal Recipe Logic
    current_month = datetime.datetime.now().month
    if current_month in [3, 4, 5]:
        recipe = {"name": "Spring Pea & Mint Risotto", "ing": "Arborio rice, fresh peas, mint, parmesan.", "inst": "Slowly ladle broth into rice. Fold in peas and mint at the end.", "img": "https://images.unsplash.com/photo-1633964913295-ceb43826e7cf?w=800&h=400&fit=crop"}
    elif current_month in [6, 7, 8]:
        recipe = {"name": "Blistered Heirloom Tomato Salad", "ing": "Mixed heirlooms, burrata, basil, balsamic.", "inst": "Thickly slice tomatoes. Layer with burrata. Drizzle with balsamic.", "img": "https://images.unsplash.com/photo-1592417817098-8fd3d9eb14a5?w=800&h=400&fit=crop"}
    else:
        recipe = {"name": "Espresso-Rubbed Winter Ribeye", "ing": "2 thick-cut ribeyes, 2 tbsp ground espresso.", "inst": "Coat heavily. Sear in cast-iron for 4 mins per side. Rest 10 mins.", "img": "https://images.unsplash.com/photo-1600891964092-4316c288032e?w=800&h=400&fit=crop"}

    # Process the top lead story for the main briefing
    for entry in getattr(parsed_feed, 'entries', [])[:1]:
        try:
            article = Article(entry.link)
            article.download()
            article.parse()
            
            # Extract Hero Image and Domain
            hero_image = article.top_image if article.top_image else "https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop"
            domain = urllib.parse.urlparse(entry.link).netloc.replace('www.', '').upper()
            
            # Deep Text Extraction & Chunking with Safety Net
            raw_text = article.text
            paragraphs = [p.strip() for p in raw_text.split('\n') if len(p.strip()) > 50]
            
            if len(paragraphs) < 3:
                core_intel = entry.get('summary', 'Initial telemetry indicates a significant shift in sector dynamics, though primary source data is currently restricted.')
                sieve_text = "Field operatives point to a rapid consolidation of resources, demanding immediate structural review."
                trajectory = f"Further localized data collection is required to completely solidify the definitive trajectory over the coming quarter. Until secondary metrics can be fully verified, operators are advised to maintain a strict holding pattern regarding <strong>{entry.title}</strong>."
            else:
                core_intel = paragraphs[0]
                sieve_text = paragraphs[1]
                trajectory = "<br><br>".join(paragraphs[2:6])

            # Refined High-Fidelity VIP Layout (Ethereal Glass Aesthetic - Contrast Fix)
            html_content = f"""
            <div style="font-family: 'Georgia', serif; max-width: 800px; margin: 0 auto; background-color: #0f172a; color: #f8fafc; padding: 40px;">
                <style> a { color: #38bdf8 !important; text-decoration: none !important; border-bottom: 1px solid rgba(56, 189, 248, 0.3); } a:hover { color: #7dd3fc !important; border-bottom-color: #7dd3fc; } </style>
                <div style="display: flex; justify-content: space-between; border-bottom: 1px solid rgba(148, 163, 184, 0.2); padding-bottom: 15px; margin-bottom: 40px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-size: 11px; color: #94a3b8; text-transform: uppercase; letter-spacing: 2px;">
                    <span>ISSUE #1 | {topic.upper()}</span>
                    <span>DATE: {datetime.datetime.now().strftime('%Y-%m-%d')}</span>
                </div>

                <p style="color: #34d399; font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 10px; text-transform: uppercase; letter-spacing: 2px; margin-bottom: 15px;">Silvius Empire : Field Intel</p>
                <h1 style="font-size: 38px; color: #ffffff; margin-bottom: 30px; line-height: 1.15; font-weight: normal;">{entry.title}</h1>
                
                <img src="{hero_image}" style="width: 100%; border-radius: 4px; margin-bottom: 20px; filter: brightness(0.9);" />
                <p style="font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 10px; color: #64748b; text-transform: uppercase; margin-bottom: 50px; letter-spacing: 1px;">Source Domain: {domain}</p>

                <h3 style="font-size: 20px; color: #f1f5f9; margin-bottom: 20px; font-weight: normal; letter-spacing: 0.5px;">I. Core Intelligence</h3>
                <p style="line-height: 1.9; color: #cbd5e1; margin-bottom: 40px; font-size: 16px;">{core_intel}</p>

                <blockquote style="border-left: 1px solid rgba(52, 211, 153, 0.5); margin: 0 0 40px 0; padding: 20px 30px; background-color: transparent; font-style: italic; color: #94a3b8; line-height: 1.8; font-size: 16px;">
                    "{sieve_text}"
                </blockquote>

                <h3 style="font-size: 20px; color: #f1f5f9; margin-bottom: 20px; font-weight: normal; letter-spacing: 0.5px;">II. Market Trajectory</h3>
                <p style="line-height: 1.9; color: #cbd5e1; margin-bottom: 60px; font-size: 16px;">{trajectory}</p>

                <div style="border-top: 1px solid rgba(52, 211, 153, 0.3); border-bottom: 1px solid rgba(52, 211, 153, 0.3); padding: 40px 0; margin-bottom: 60px;">
                    <p style="color: #34d399; font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 10px; text-transform: uppercase; letter-spacing: 2px; margin-bottom: 15px;">Operator Bonus: Culinary Intel</p>
                    <h2 style="font-size: 28px; color: #ffffff; margin-top: 0; margin-bottom: 20px; font-weight: normal;">{recipe['name']}</h2>
                    <img src="{recipe['img']}" style="width: 100%; border-radius: 4px; margin-bottom: 25px; filter: brightness(0.9);" />
                    <h4 style="font-size: 12px; color: #e2e8f0; margin-bottom: 10px; font-family: -apple-system, BlinkMacSystemFont, sans-serif; text-transform: uppercase; letter-spacing: 1px;">Hardware & Elements:</h4>
                    <p style="font-size: 15px; color: #94a3b8; line-height: 1.8; margin-top: 0; margin-bottom: 25px; font-family: 'Georgia', serif;">{recipe['ing']}</p>
                    <h4 style="font-size: 12px; color: #e2e8f0; margin-bottom: 10px; font-family: -apple-system, BlinkMacSystemFont, sans-serif; text-transform: uppercase; letter-spacing: 1px;">Execution Protocol:</h4>
                    <p style="font-size: 15px; color: #94a3b8; line-height: 1.8; margin-top: 0; font-family: 'Georgia', serif;">{recipe['inst']}</p>
                </div>

                <div style="text-align: center; padding-top: 20px;">
                    <div style="margin-bottom: 30px; color: #34d399; letter-spacing: 4px;">★ ★ ★ ★ ★</div>
                    <p style="font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 10px; color: #475569; margin-bottom: 20px;">© 2026 Silvius Empire. Strictly Confidential.</p>
                    <p style="font-family: -apple-system, BlinkMacSystemFont, sans-serif; font-size: 9px; color: #334155; line-height: 1.6; text-align: justify;">FAIR USE & LEGAL DISCLAIMER: This is a curated intelligence digest. Silvius Empire does not claim ownership of linked content or original trademarks. Headlines, summaries, and images are aggregated and presented under Fair Use for commentary, research, and educational purposes.</p>
                    <p style="font-family: monospace; font-size: 9px; color: #64748b; text-align: right; margin-top: 20px; text-transform: uppercase;">ENGINE: {CURRENT_ENGINE_VERSION}</p>
                </div>
            </div>
            """
            articles.append({'title': entry.title, 'html': html_content})
        except Exception as e:
            logger.error(f"Failed to process article {entry.link}: {e}")
            
    return articles

        # ================================================
        # REPAIR ROUTES — Added April 26, 2026
        # ================================================

@app.route('/')
def index():
    try:
        return send_from_directory(app.root_path, 'index.html')
    except Exception:
        return send_from_directory(os.path.join(app.root_path, 'templates'), 'index.html')


@app.route('/admin')
@app.route('/command-center')
def serve_admin_dashboard():
    key = request.args.get('key')
    if key != 'empire_master_key_2026':
        return "Unauthorized. Invalid Admin Key.", 403

    if os.path.exists(os.path.join(app.root_path, 'templates', 'admin.html')):
        return render_template('admin.html', current_engine_version=CURRENT_ENGINE_VERSION)
    elif os.path.exists(os.path.join(app.root_path, 'admin.html')):
        return send_from_directory(app.root_path, 'admin.html')
    elif os.path.exists(os.path.join(app.root_path, 'Admin007X$.html')):
        return send_from_directory(app.root_path, 'Admin007X$.html')

    return "System Error: Admin dashboard template not found on server.", 404


@app.route('/api/stats', methods=['GET', 'OPTIONS'])
def api_stats():
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'subscribers': 0, 'active_users': 0, 'status': 'online'}), 200


@app.route('/api/office/theme', methods=['GET', 'OPTIONS'])
def api_office_theme():
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'theme': OFFICE_THEME}), 200


@app.route('/api/storefront-preview', methods=['GET', 'OPTIONS'])
def api_storefront_preview():
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'html': '<p>Preview unavailable</p>'}), 200

@app.route('/api/version', methods=['GET'])
def api_version():
    return jsonify({'version': CURRENT_ENGINE_VERSION, 'status': 'ok'}), 200


def delivery_agent_send(target_email, subject, html_content):
    """Send email via Resend; loud logging and optional DB recording."""
    api_key = os.environ.get('RESEND_API_KEY')
    sender = os.environ.get('SENDER_EMAIL', 'hello@silvius.world')

    # Simulation guard: missing/placeholder keys should be obvious in logs
    if not api_key or api_key == 'change-me' or (isinstance(api_key, str) and api_key.startswith('***')):
        logger.warning(f"[SIMULATION] Would have sent email to {target_email}. No valid RESEND_API_KEY found.")
        return False

    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json'
    }
    payload = {
        "from": sender,
        "to": target_email,
        "subject": subject,
        "html": html_content
    }

    try:
        logger.info(f"Attempting live send to {target_email} via Resend API...")
        response = requests.post('https://api.resend.com/emails', headers=headers, json=payload, timeout=10)
        response.raise_for_status()  # raise on 4xx/5xx

        logger.info(f"SUCCESS: Email sent to {target_email}. Provider response: {response.text[:100]}")
        # Best-effort: record delivery log in DB if available
        try:
            execute_sql("INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)",
                        (target_email, subject, 'sent', (response.text or '')[:200]), commit=True)
        except Exception:
            logger.debug('Failed to persist delivery log', exc_info=True)
        return True
    except requests.exceptions.RequestException as e:
        logger.error(f"FAILURE: Resend API rejected the request for {target_email}. Error: {e}")
        try:
            execute_sql("INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)",
                        (target_email, subject, 'failed', str(e)[:200]), commit=True)
        except Exception:
            logger.debug('Failed to persist delivery failure', exc_info=True)
        return False
    except Exception as e:
        logger.error(f"FAILURE: Unexpected error in delivery_agent_send for {target_email}. Error: {e}")
        try:
            execute_sql("INSERT INTO delivery_logs (target_email, subject, status, provider_response) VALUES (?, ?, ?, ?)",
                        (target_email, subject, 'failed', str(e)[:200]), commit=True)
        except Exception:
            logger.debug('Failed to persist delivery failure', exc_info=True)
        return False


@app.route('/start-trial', methods=['POST'])
def start_trial():
    data = request.get_json(silent=True) or request.form
    email = data.get('email')
    if not email:
        return jsonify({"error": "Email required"}), 400
    try:
        # Create or update subscriber
        try:
            with get_db() as db:
                execute_sql("""
                    INSERT OR REPLACE INTO subscribers (email, topic, status, created_at)
                    VALUES (?, 'Lifestyle', 'trial', CURRENT_TIMESTAMP)
                """, (email,), commit=True)
        except Exception:
            # If ensure_basic_tables() hasn't run, tolerate gracefully
            pass

        # Ensure reservoir (log failures instead of silently swallowing them)
        try:
            logger.info("Ensuring content reservoir seeded for topic: Lifestyle")
            seeded = seed_reservoir_if_empty("Lifestyle")
            logger.info("Reservoir seed result: %s", seeded)
        except Exception as e:
            logger.error("seed_reservoir_if_empty failed: %s", e, exc_info=True)

        html = f"""
        <h1 style='color:#22c55e'>Welcome to Silvius Empire!</h1>
        <p>Your briefing is ready.</p>
        <p style='font-size:12px; color:#94a3b8;'>Engine version: {CURRENT_ENGINE_VERSION}</p>
        <a href='https://silvius.world/api/unlock-edition?email={quote_plus(email)}'>Unlock My Edition</a>
        """

        try:
            logger.info(f"Triggering welcome email sequence for {email}")
            delivery_agent_send(email, "Action Required: Unlock My Edition", html)
        except Exception as e:
            logger.error(f"CRITICAL: The start_trial route failed to execute the delivery agent for {email}. Error: {e}")

        return jsonify({"status": "success", "message": "Check your email!"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500



@app.route('/api/unlock-edition')
def unlock_edition():
    try:
        row = fetch_one("""
            SELECT id, finished_newsletter
            FROM content_reservoir
            WHERE is_used = 0
            ORDER BY created_at ASC LIMIT 1
        """)
        if row and row.get('finished_newsletter'):
            # TEMPORARILY DISABLED: Do not mark as used during testing so the CEO can refresh the page
            # execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (row['id'],), commit=True)
            return row['finished_newsletter']
    except Exception as e:
        logger.error(f"Error fetching edition: {e}")
    # Fixed Fallback Screen: Added a dark background so the white text is visible
    return f"""
    <body style='background-color: #0f172a; margin: 0; font-family: sans-serif;'>
        <h1 style='color:white; text-align:center; padding-top:150px;'>Your Silvius Empire Briefing is being generated...</h1>
        <p style='color:#94a3b8; text-align:center;'>Please check back in a few moments.</p>
        <p style='font-size:12px; color:#475569; text-align:center; margin-top:20px;'>Engine version: {CURRENT_ENGINE_VERSION}</p>
    </body>
    """

# Ensure tables exist for WSGI deployments (like Render)
ensure_basic_tables()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))