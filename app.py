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
        title_text = _clean_text(entry.get('title', f'Radar Sweep: {topic_text}')) or f'Radar Sweep: {topic_text}'
        clean_title = html.escape(title_text)
        lead_link = str(entry.get('link', '#') or '#')
        safe_source = html.escape(urlparse(lead_link).netloc.upper() if lead_link != '#' else 'MARKET SOURCE')


<<<<<<< HEAD
# ================================================
# REPAIR ROUTES — Added April 26, 2026
# ================================================

@app.route('/api/stats')
def api_stats():
    return jsonify({"status": "ok", "engine": "running", "message": "Flask is live"})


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

        # Ensure reservoir
        try:
            seed_reservoir_if_empty("Lifestyle")
        except Exception:
            pass

        html = f"""
        <h1 style='color:#22c55e'>Welcome to Silvius Empire!</h1>
        <p>Your briefing is ready.</p>
        <a href='https://silvius.world/api/unlock-edition?email={email}'>Unlock My Edition</a>
        """

        try:
            delivery_agent_send(email, "Action Required: Unlock My Edition", html)
        except Exception:
            # Log will capture failures; still return success for signup flow
            pass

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
            try:
                execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (row['id'],), commit=True)
            except Exception:
                pass
            return row['finished_newsletter']
    except Exception:
        pass
    return "<h1 style='color:white;text-align:center;padding:100px;'>Your Silvius Empire Briefing is loading...</h1>"


=======
# ================================================
# REPAIR ROUTES — Added April 26, 2026
# ================================================

@app.route('/api/stats')
def api_stats():
    return jsonify({"status": "ok", "engine": "running", "message": "Flask is live"})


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

        # Ensure reservoir
        try:
            seed_reservoir_if_empty("Lifestyle")
        except Exception:
            pass

        html = f"""
        <h1 style='color:#22c55e'>Welcome to Silvius Empire!</h1>
        <p>Your briefing is ready.</p>
        <a href='https://silvius.world/api/unlock-edition?email={email}'>Unlock My Edition</a>
        """

        try:
            delivery_agent_send(email, "Action Required: Unlock My Edition", html)
        except Exception:
            # Log will capture failures; still return success for signup flow
            pass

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
            try:
                execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (row['id'],), commit=True)
            except Exception:
                pass
            return row['finished_newsletter']
    except Exception:
        pass
    return "<h1 style='color:white;text-align:center;padding:100px;'>Your Silvius Empire Briefing is loading...</h1>"

>>>>>>> 87d10a3d394ba566307572b4394556b70608395e