"""Silvius app (curator upgrade)

This file restores the HTML sanitization helpers and ensures the
scraper always passes raw text through the curator before producing
the final HTML inserted into `content_reservoir`.
"""

import os
import sqlite3
import datetime
import logging
import re
import html

from flask import (
    Flask,
    request,
    jsonify,
    make_response,
    send_from_directory,
    redirect,
    render_template,
    session,
    send_file,
)
from flask_cors import CORS

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('silvius')

DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')

app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'default-dev-secret-do-not-use-in-production')


# ----------------------
# DB helpers
# ----------------------


def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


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


def query_sql(query, params=(), one=False):
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        rows = cursor.fetchall()
        if one:
            return dict(rows[0]) if rows else None
        return [dict(r) for r in rows]


def fetch_one(query, params=()):
    return query_sql(query, params, one=True)


def ensure_basic_tables():
    execute_sql('''
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
    ''', commit=True)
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
            raw_source_data TEXT,
            raw_newsletter TEXT,
            finished_newsletter TEXT,
            sanitized_at TEXT,
            is_used INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''', commit=True)


# ----------------------
# Curator helpers (restored)
# ----------------------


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


def sanitize_article_html(article_text, top_image=None):
    """Sanitize and normalize article HTML/text for email delivery.

    - Strips dangerous tags
    - Ensures anchors are styled (white, no-underline), open safely
    - Ensures images have email-friendly inline styles
    - Falls back to simple paragraph wrapping if BeautifulSoup is not available
    """
    try:
        from bs4 import BeautifulSoup
    except Exception:
        # Simple fallback: escape text and wrap paragraphs
        try:
            parts = [p.strip() for p in str(article_text or '').split('\n') if p.strip()]
        except Exception:
            parts = [str(article_text or '')]
        html_parts = []
        if top_image:
            html_parts.append(f'<img src="{html.escape(str(top_image))}" style="max-width:100%; border-radius:8px; margin-bottom:20px; display:block;" />')
        for p in parts:
            html_parts.append(f'<p style="color:#cbd5e1; line-height:1.6; margin-bottom:16px; font-family: sans-serif;">{html.escape(p)}</p>')
        return '\n'.join(html_parts)

    soup = BeautifulSoup(article_text or '', 'html.parser')
    # remove disallowed tags
    for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside', 'form', 'iframe']):
        node.decompose()

    # Normalize images
    for img in soup.find_all('img'):
        img.attrs.pop('width', None)
        img.attrs.pop('height', None)
        base_style = img.get('style', '')
        add_style = 'max-width:100%; border-radius:8px; margin-bottom:20px; display:block;'
        img['style'] = (base_style + ';' + add_style).strip(';')
        # If src missing, remove
        if not img.get('src'):
            img.decompose()

    # Style anchors to avoid raw blue links in emails
    for a in soup.find_all('a'):
        href = a.get('href')
        a['style'] = 'color:#ffffff; text-decoration:none;'
        if href:
            a['target'] = '_blank'
            a['rel'] = 'noopener noreferrer'
        else:
            # no href, just render text
            a.replace_with(a.get_text())

    # If document lacks paragraph structure, create paragraphs from text
    if not soup.find_all('p'):
        raw_text = soup.get_text('\n', strip=True)
        paras = [p.strip() for p in raw_text.split('\n') if p.strip()]
        out = []
        if top_image:
            out.append(f'<img src="{html.escape(str(top_image))}" style="max-width:100%; border-radius:8px; margin-bottom:20px; display:block;" />')
        for p in paras:
            out.append(f'<p style="color:#cbd5e1; line-height:1.6; margin-bottom:16px; font-family: sans-serif;">{html.escape(p)}</p>')
        return '\n'.join(out)

    # Ensure paragraphs have email-friendly inline styles
    for p in soup.find_all('p'):
        existing = p.get('style', '')
        p['style'] = (existing + '; color:#cbd5e1; line-height:1.6; margin-bottom:16px; font-family: sans-serif;').strip(';')

    # Prepend top image if provided and not already present
    if top_image and not soup.find('img'):
        img_tag = soup.new_tag('img', src=str(top_image))
        img_tag['style'] = 'max-width:100%; border-radius:8px; margin-bottom:20px; display:block;'
        soup.insert(0, img_tag)

    return str(soup)


# small helper for fallback topic images
def get_fallback_image(index=0):
    pool = [
        'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop',
        'https://images.unsplash.com/photo-1518770660439-4636190af475?w=800&h=400&fit=crop',
        'https://images.unsplash.com/photo-1486406146926-c627a92ad1ab?w=800&h=400&fit=crop'
    ]
    return pool[index % len(pool)]


def get_topic_image(topic_str, seed_string='fallback'):
    topic_images = {
        'fashion': ['https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop'],
        'travel': ['https://images.unsplash.com/photo-1436491865332-7a61a109cc05?w=800&h=400&fit=crop'],
        'food': ['https://images.unsplash.com/photo-1547592180-85f173990554?w=800&h=400&fit=crop']
    }
    defaults = [
        'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop',
        'https://images.unsplash.com/photo-1518770660439-4636190af475?w=800&h=400&fit=crop',
    ]
    pool = topic_images.get(str(topic_str or '').strip().lower(), defaults)
    seed = sum(ord(c) for c in str(seed_string or 'fallback'))
    try:
        return pool[seed % len(pool)]
    except Exception:
        return get_fallback_image(seed)


# ----------------------
# Scraper generator (uses curator helpers)
# ----------------------


def generate_article_batch(topic="General"):
    logger = logging.getLogger(__name__)
    logger.info(f"Generating curated article batch for topic: {topic}")

    try:
        from newspaper import Article
    except Exception:
        logger.error("newspaper3k is not installed; generator will skip deep extraction.")
        return []

    try:
        import feedparser
        from urllib.parse import quote as urlquote
    except Exception:
        logger.debug('Feedparser missing; aborting batch generation')
        return []

    encoded = urlquote(str(topic))
    feed_url = f"https://news.google.com/rss/search?q={encoded}&hl=en-US&gl=US&ceid=US:en"
    parsed_feed = feedparser.parse(feed_url)
    articles = []

    for entry in getattr(parsed_feed, 'entries', [])[:5]:
        try:
            link = entry.get('link') or entry.get('id') or None
            if not link:
                continue

            art = Article(link)
            art.download(); art.parse()

            hero = getattr(art, 'top_image', None) or get_topic_image(topic, link) or get_fallback_image(0)
            raw_text = getattr(art, 'text', '') or entry.get('summary', '') or ''

            # paragraph extraction for the_gold_sieve
            paragraphs = [p.strip() for p in raw_text.split('\n') if len(p.strip()) > 40]
            gold = the_gold_sieve(paragraphs)

            # sanitize and normalize HTML
            clean_html = sanitize_article_html(raw_text or '', hero)

            # Build curated piece
            curated = []
            curated.append('<div style="max-width:800px;margin:0 auto;background-color:#0f172a;padding:20px;border-radius:8px;color:#f8fafc;">')
            if hero:
                curated.append(f'<img src="{html.escape(str(hero))}" style="max-width:100%; border-radius:8px; margin-bottom:20px; display:block;" />')
            curated.append(clean_html)
            if gold:
                curated.append(f'<blockquote style="border-left:3px solid #10b981;padding:12px 16px;background-color:#1e293b;color:#94a3b8;margin-top:16px;">{html.escape(gold)}</blockquote>')
            curated.append('</div>')

            curated_html = '\n'.join(curated)

            articles.append({'title': entry.get('title') or '', 'html': curated_html, 'hero': hero, 'meta': {'source': link}})
        except Exception as e:
            logger.debug(f"Failed to process entry {entry.get('link')}: {e}", exc_info=True)

    return articles


# ----------------------
# Routes (minimal)
# ----------------------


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
    if os.path.exists(os.path.join(app.template_folder, 'admin.html')):
        return render_template('admin.html')
    if os.path.exists('admin.html'):
        return send_file('admin.html')
    if os.path.exists('Admin007X$.html'):
        return send_file('Admin007X$.html')
    return "System Error: Admin dashboard template not found.", 404


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    data = request.get_json(silent=True) or (request.form.to_dict() if request.form else {}) or {}
    email = (data.get('email') or '').strip().lower()
    if not email or '@' not in email:
        return jsonify({"error": "Email required"}), 400
    expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    plan = f'Free Trial (Expires: {expiry})'
    preferred_topic = (data.get('preferred_topic') or data.get('topic') or 'General')
    now = _utc_now_iso()
    try:
        existing = fetch_one('SELECT id FROM subscribers WHERE email = ?', (email,))
        if existing:
            execute_sql('UPDATE subscribers SET plan = ?, last_engaged = ?, topic_preference = ? WHERE email = ?', (plan, now, preferred_topic, email), commit=True)
        else:
            execute_sql('INSERT INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference) VALUES (?, ?, ?, ?, ?, ?)', (email, plan, now, now, 'trial', preferred_topic), commit=True)
        return jsonify({'ok': True, 'email': email, 'plan': plan}), 200
    except Exception as e:
        logger.exception('start-trial failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500


if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))
