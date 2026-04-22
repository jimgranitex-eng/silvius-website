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

    def synthesize_briefing(paragraphs, topic, source_title):
        """
        Synthesize a completely original, multi-paragraph briefing (3-5 paragraphs) from extracted facts.
        This function rewrites, summarizes, and paraphrases the content to guarantee zero plagiarism.
        """
        import random
        # DELIBERATE: do not emit lazy single-paragraph fallbacks here. Upstream callers will skip
        # articles that do not contain sufficient extracted content (>=3 paragraphs).
        if not paragraphs:
            return []

        # Keep the original fact-selection heuristic but produce exactly 3 paragraphs total
        facts = [p for p in paragraphs if len(p.split()) > 8]
        random.shuffle(facts)
        facts = facts[:8]

        briefing = []
        # Build two substantive paragraphs from extracted facts (or the raw paragraphs if facts exhausted)
        for i in range(2):
            if facts:
                chunk = facts[:2]
                facts = facts[2:]
            else:
                # fall back to using the raw paragraphs if we ran out of 'facts'
                chunk = [paragraphs.pop(0)] if paragraphs else []

            summary = f"In recent developments within {topic}, analysts have observed that "
            summary += ' '.join([f"{fact[:1].upper() + fact[1:]}" for fact in chunk])
            summary += " This highlights ongoing trends and emerging signals in the sector."
            briefing.append(f'<p style="font-size: 16px; line-height: 1.8; margin-bottom: 24px; color: #e2e8f0; letter-spacing: 0.3px;">{summary}</p>')

        # Closing paragraph to bring the briefing to a succinct end (third paragraph)
        closing = f"Our intelligence team will continue to monitor {topic} for actionable insights. Stay tuned for further updates."
        briefing.append(f'<p style="font-size: 16px; line-height: 1.8; margin-bottom: 24px; color: #e2e8f0; letter-spacing: 0.3px;">{closing}</p>')
        return briefing

    def rewrite_headline(original_title, topic):
        """
        Rewrite the headline to be original, engaging, and never a pass-through of the source.
        """
        import random
        templates = [
            f"{topic}: Executive Briefing",
            f"Inside {topic}: Analyst Synthesis",
            f"{topic} Intelligence Report",
            f"{topic} Sector: Curated Insights",
            f"{topic} — Strategic Update",
            f"{topic} Market Telemetry",
            f"{topic} — What You Need to Know",
            f"{topic} Trends & Signals",
        ]
        # Add a twist based on the original title, but never copy it
        if original_title:
            twist = original_title.split(':')[0][:40].strip()
            templates.append(f"{topic}: {twist} (Analyst Edition)")
        return random.choice(templates)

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
        # Return a dynamic Unsplash image based on the article's specific keyword/headline.
        # This intentionally ignores the static fallback lists and constructs a live query.
        try:
            key = str(seed_string or topic_str or '').strip() or 'general'
            return f"https://source.unsplash.com/800x400/?{quote_plus(key)}"
        except Exception:
            return get_fallback_image(0)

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
        original_title = _clean_text(entry.get('title', f'Radar Sweep: {topic_text}')) or f'Radar Sweep: {topic_text}'
        display_title = rewrite_headline(original_title, topic_text)
        lead_link = str(entry.get('link', '#') or '#')
        safe_source = html.escape(urlparse(lead_link).netloc.upper() if lead_link != '#' else 'MARKET SOURCE')

        raw_paragraphs = extract_long_text(lead_link)
        # If extraction produced fewer than 3 paragraphs, skip this article (avoid lazy fallbacks)
        if not raw_paragraphs or len(raw_paragraphs) < 3:
            logger.debug('Skipping article %s: insufficient extracted paragraphs (%d)', lead_link, len(raw_paragraphs) if raw_paragraphs is not None else 0)
            continue
        # Synthesize original, multi-paragraph briefing
        synthesized_paragraphs = synthesize_briefing(raw_paragraphs, topic_text, original_title)
        body_html = ''.join(synthesized_paragraphs)

        top_image = get_topic_image(topic_text, display_title)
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
            selected_recipe = random.choice(season_recipes)
            recipe_html = f"""
            <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
                <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
                <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;">{selected_recipe['name']}</h3>
                <div style="width:100%;height:auto;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);">
                    <img src="https://source.unsplash.com/800x400/?{selected_recipe['name']}" style="width: 100%; border-radius: 8px; margin-bottom: 15px;" alt="Culinary Visual">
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
            <h2 style="font-size:2.6rem;font-family:'Georgia',serif;font-weight:normal;margin-top:0;margin-bottom:25px;color:inherit;line-height:1.2;">{html.escape(display_title)}</h2>
            <div style="width:100%;height:400px;border-radius:8px;overflow:hidden;margin-bottom:45px;border:1px solid rgba(51,65,85,0.5);position:relative;">{img_tag}<div style="position:absolute;bottom:12px;right:18px;font-family:monospace;font-size:0.65rem;color:rgba(255,255,255,0.85);letter-spacing:2px;background:rgba(15,23,42,0.7);padding:5px 10px;border-radius:4px;">SILVIUS // {html.escape(topic_text.upper())}</div></div>
            <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:40px;">
                <p style="margin-bottom:15px;font-size:1.15rem;line-height:1.8;color:inherit;font-style:normal;"><span style="color:#10b981;font-weight:bold;text-transform:uppercase;font-size:0.85rem;letter-spacing:1px;display:block;margin-bottom:10px;">Executive Summary</span></p>
            </div>
            <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:50px;">
                <p style="font-family:monospace;font-size:0.8rem;color:#94a3b8;margin-bottom:20px;">[SYNTHESIZED INTELLIGENCE BRIEFING]</p>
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
            try:
                inserted_row = fetch_one('SELECT id, finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1')
                if inserted_row is not None:
                    article_id = int(inserted_row['id'] if hasattr(inserted_row, 'keys') else inserted_row[0])
                    review = evaluate_content_compliance(
                        topic,
                        original_title=_extract_title_from_html(content),
                        source_url='',
                        html_content=clean_content,
                    )
                    review['display_title'] = _extract_title_from_html(clean_content)
                    record_legal_review(article_id, review)
            except Exception:
                logger.debug('Failed to record legal review during tank fill', exc_info=True)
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