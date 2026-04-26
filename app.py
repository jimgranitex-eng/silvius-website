"""Silvius web app (cleaned merge)

This is a conservative, merged version of the previous `app.py` intended
to restore the canonical API endpoints while preserving database helpers
and admin checks. A conflicted snapshot was saved to `merge_baks/app_conflicted.py`.

If you need a more feature-complete merge (preserving all auxiliary helpers),
compare `merge_baks/*` and reintroduce helpers as needed.
"""

import os
import sqlite3
import datetime
import logging
import re
import requests
import html as _html
import json
import types
import base64
from contextlib import contextmanager
from urllib.parse import urlparse, quote_plus

# Optional third-party libraries (import lazily/fallbacks where appropriate)
try:
    import feedparser
except Exception:
    feedparser = None

try:
    import bleach
except Exception:
    bleach = None

try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None

try:
    from sqlalchemy import create_engine
except Exception:
    create_engine = None
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session, send_file
from flask_cors import CORS
import functools


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('silvius')


DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')


app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'default-dev-secret-do-not-use-in-production')

# NOTE: previous import-time call to ensure_basic_tables() removed from here
# and moved to the end of the file after the function definitions so the
# function is defined before it is invoked (prevents NameError on import).

MASTER_STATUS = 'active'
ENGINE_STATE = 'ONLINE'
DIVISION_STATUS = {'6': 'active', '2': 'active', '9': 'active'}
FACTORY_ENABLED = True
OFFICE_THEME = (os.environ.get('OFFICE_THEME') or 'General Market Radar').strip() or 'General Market Radar'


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


def scalar(query, params=()):
    row = query_sql(query, params, one=True)
    if row:
        return list(row.values())[0]
    return None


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


def current_admin_api_key():
    return (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY') or '').strip()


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


def evaluate_content_compliance(topic, original_title='', source_url='', html_content=''):
    # Conservative stub used in absence of agents package.
    return {'status': 'pending_manual', 'auto_approved': 0, 'notes': 'Stubbed compliance check.'}


def record_legal_review(article_id, review):
    try:
        execute_sql('''INSERT INTO legal_reviews (article_id, topic, original_title, display_title, source_url, source_domain, image_mode, text_mode, status, auto_approved, notes, checked_at, approved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (int(article_id), str(review.get('topic') or ''), str(review.get('original_title') or ''), str(review.get('display_title') or ''), str(review.get('source_url') or ''), str(review.get('source_domain') or ''), str(review.get('image_mode') or ''), str(review.get('text_mode') or ''), str(review.get('status') or 'pending_manual'), int(review.get('auto_approved') or 0), str(review.get('notes') or ''), str(review.get('checked_at') or _utc_now_iso()), str(review.get('approved_at') or '')), commit=True)
    except Exception:
        logger.debug('Failed to store legal review', exc_info=True)


def send_welcome_email(target_email):
    api_key = os.environ.get('RESEND_API_KEY')
    sender = os.environ.get('SENDER_EMAIL', 'hello@silvius.world')
    
    if not api_key:
        logger.warning(f"Simulation: Would have sent welcome email to {target_email} (RESEND_API_KEY missing)")
        return False
        
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json'
    }
    
    payload = {
        "from": sender,
        "to": target_email,
        "subject": "Welcome to the Newsletter Empire",
        "html": "<strong>Your unfair edge starts here.</strong><br><br>Welcome to the inner circle."
    }
    
    try:
        # 10 second timeout to prevent blocking WSGI workers
        response = requests.post('https://api.resend.com/emails', headers=headers, json=payload, timeout=10)
        response.raise_for_status()
        logger.info(f"Successfully sent welcome email to {target_email}")
        return True
    except Exception as e:
        logger.error(f"Failed to send welcome email via Resend: {e}")
        return False


# --- Content pipeline helpers (restore missing engine & AI exports) ----------------


def _make_engine():
    """Create a SQLAlchemy engine when available, otherwise provide a tiny
    fallback engine with a contextmanager that yields a sqlite3.Connection.
    This ensures scripts like `scripts/content_factory.py` can import
    `engine` and call `engine.begin()` regardless of SQLAlchemy availability.
    """
    raw = os.environ.get('DATABASE_URL', '') or ''
    if raw:
        dburl = raw
        if dburl.startswith('postgres://'):
            dburl = dburl.replace('postgres://', 'postgresql+psycopg2://', 1)
    else:
        dburl = f"sqlite:///{DB_PATH}"

    if create_engine:
        try:
            connect_args = {'check_same_thread': False} if dburl.startswith('sqlite:///') else {}
            return create_engine(dburl, future=True, connect_args=connect_args)
        except Exception:
            logger.debug('SQLAlchemy create_engine failed; falling back to simple engine', exc_info=True)

    # Simple fallback engine using sqlite3.Connection semantics
    class _SimpleEngine:
        def __init__(self, path):
            self.path = path

        @contextmanager
        def begin(self):
            conn = sqlite3.connect(self.path, timeout=10)
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    return _SimpleEngine(DB_PATH)


# Expose engine for scripts that import it
engine = _make_engine()


def run_ai_task(system_prompt: str, user_prompt: str, model: str = None, timeout: int = 30):
    """Run a chat-style AI task. Prefer OpenAI when API key is present; fall back
    to a simple deterministic sanitizer / splitter when not available.
    Returns the assistant text as a string.
    """
    key = os.environ.get('OPENAI_API_KEY') or os.environ.get('OPENAI_KEY')
    model = model or os.environ.get('OPENAI_MODEL') or 'gpt-3.5-turbo'
    if key:
        try:
            url = 'https://api.openai.com/v1/chat/completions'
            headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
            payload = {
                'model': model,
                'messages': [
                    {'role': 'system', 'content': system_prompt},
                    {'role': 'user', 'content': user_prompt},
                ],
                'temperature': 0.0,
            }
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            return data['choices'][0]['message']['content'].strip()
        except Exception:
            logger.debug('run_ai_task: OpenAI request failed; using fallback', exc_info=True)

    # Simple fallback
    out = user_prompt
    # remove scripts and dangerous tags
    out = re.sub(r'(?is)<script.*?>.*?</script>', '', out)
    if bleach:
        out = bleach.clean(out, tags=['h2', 'h3', 'p', 'div', 'img', 'strong', 'em', 'ul', 'li', 'br', 'a'], attributes={'a': ['href', 'title'], 'img': ['src', 'alt']}, strip=True)

    # If the system prompt requests 3 parts separated by the special delimiter,
    # try to provide that delimiter so downstream code can split reliably.
    if isinstance(system_prompt, str) and '|||---|||' in system_prompt:
        paras = [p.strip() for p in out.split('\n\n') if p.strip()]
        if not paras:
            paras = [out]
        parts = []
        per = max(1, len(paras) // 3)
        for i in range(3):
            chunk = '\n\n'.join(paras[i * per:(i + 1) * per]) or paras[i] if i < len(paras) else out[:400]
            parts.append(f"<h2>Part {i+1}</h2><p>{chunk}</p>")
        return '|||---|||'.join(parts)

    return out


def sanitize_newsletter_html(html_content: str) -> str:
    """Sanitize newsletter HTML to a safe subset. Uses bleach when available,
    otherwise strips <script> tags as a conservative fallback.
    """
    if not html_content:
        return ''
    # Normalize entities first
    try:
        clean_in = _html.unescape(html_content)
    except Exception:
        clean_in = html_content

    if bleach:
        allowed_tags = ['h1', 'h2', 'h3', 'p', 'img', 'div', 'strong', 'em', 'ul', 'li', 'ol', 'br', 'a']
        allowed_attrs = {'a': ['href', 'title', 'rel', 'target'], 'img': ['src', 'alt', 'width', 'height'], '*': ['class']}
        cleaned = bleach.clean(clean_in, tags=allowed_tags, attributes=allowed_attrs, strip=True)
        # remove inline event handlers just in case
        cleaned = re.sub(r'\s+on\w+\s*=\s*"[^"]*"', '', cleaned)
        try:
            cleaned = bleach.linkify(cleaned)
        except Exception:
            pass
        return cleaned

    # conservative regexp fallback
    cleaned = re.sub(r'(?is)<script.*?>.*?</script>', '', clean_in)
    return cleaned


def extract_deep_content_and_image(link: str, feed_summary: str = None, feed_title: str = None):
    """Attempt to extract deep article text and a lead image for a given URL.
    Prefer `newspaper` when available; fall back to the feed summary.
    Returns (html_paragraphs, image_src).
    """
    text = None
    image = None

    # Try newspaper3k when available
    try:
        import newspaper
        Article = newspaper.Article
        art = Article(link)
        try:
            art.download()
            art.parse()
            text = getattr(art, 'text', None)
            image = getattr(art, 'top_image', None)
        except Exception:
            text = None
    except Exception:
        pass

    if not text:
        text = feed_summary or feed_title or ''

    # Build paragraphs
    paras = [p.strip() for p in text.split('\n\n') if p.strip()]
    if not paras:
        paras = [text.strip()] if text else []
    html_paras = ''.join(f'<p>{p}</p>' for p in paras)

    # Determine an image; prefer the extracted image, otherwise a tiny SVG placeholder
    if not image:
        try:
            domain = urlparse(link).netloc or ''
        except Exception:
            domain = ''
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="300"><rect width="100%" height="100%" fill="#111827"/><text x="50%" y="50%" fill="#e5e7eb" font-size="24" text-anchor="middle">{domain}</text></svg>'
        image = 'data:image/svg+xml;utf8,' + svg.replace('\n', '')

    return html_paras, image


def generate_article_batch(topic: str = 'General Market Radar'):
    """Return a list of HTML fragments (5 by default) for the requested topic.
    Prefer unused rows from `content_reservoir`. If empty, fall back to RSS
    feed parsing and light extraction.
    """
    try:
        rows = query_sql("SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 5", (topic,)) or []
    except Exception:
        rows = []

    out = []
    if rows:
        for r in rows:
            text_html = r.get('finished_newsletter') or r.get('raw_newsletter') or ''
            out.append(sanitize_newsletter_html(text_html))
        while len(out) < 5:
            out.append(out[-1])
        return out

    # Feed fallback
    feed_url = os.environ.get('DEFAULT_FEED_URL') or f'https://news.google.com/rss/search?q={quote_plus(topic)}'
    try:
        if feedparser:
            feed = feedparser.parse(feed_url)
        else:
            feed = types.SimpleNamespace(entries=[])
    except Exception:
        feed = types.SimpleNamespace(entries=[])

    entries = getattr(feed, 'entries', []) or []
    if not entries:
        # Minimal placeholder
        for i in range(5):
            out.append(sanitize_newsletter_html(f'<div class="briefing-document"><h2>{topic}</h2><p>No feed content available.</p></div>'))
        return out

    for i in range(min(5, len(entries))):
        entry = entries[i]
        title = _html.unescape(entry.get('title') if isinstance(entry, dict) else getattr(entry, 'title', ''))
        link = entry.get('link') if isinstance(entry, dict) else getattr(entry, 'link', '')
        summary = entry.get('summary') if isinstance(entry, dict) else getattr(entry, 'summary', '')
        body_paras, img = extract_deep_content_and_image(link, feed_summary=summary, feed_title=title)
        item_html = f'<div class="briefing-document"><h2>{title}</h2><div class="lead"><img alt="Briefing Detail" src="{img}"/></div><h3>Secondary Dossier</h3><div class="content">{body_paras}</div></div>'
        out.append(sanitize_newsletter_html(item_html))

    # Ensure exactly 5 items
    while len(out) < 5:
        out.append(out[-1])
    return out


def seed_reservoir_if_empty(topic: str = 'General Market Radar'):
    """Seed `content_reservoir` with a generated batch when the tank is empty for
    the given topic. Returns count inserted.
    """
    try:
        row = fetch_one("SELECT COUNT(*) as cnt FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,))
        cnt = int(list(row.values())[0]) if row else 0
    except Exception:
        cnt = 0

    if cnt > 0:
        return cnt

    batch = generate_article_batch(topic)
    inserted = 0
    now = _utc_now_iso()
    try:
        for html_block in batch:
            execute_sql("INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at) VALUES (?, ?, ?, 0, ?)", (topic, 'auto_seed', html_block, now), commit=True)
            inserted += 1
    except Exception:
        logger.debug('seed_reservoir_if_empty: DB insert failed', exc_info=True)
    return inserted


def delivery_agent_send(target_email: str, subject: str, html_content: str) -> bool:
    """Primary delivery bridge used by web and Celery tasks.
    Uses Resend when RESEND_API_KEY is present; otherwise simulates and
    records a delivery_logs entry for diagnostics.
    Returns True when the message was queued/sent (or simulated ok), False on failure.
    """
    api_key = os.environ.get('RESEND_API_KEY')
    sender = os.environ.get('SENDER_EMAIL', 'hello@silvius.world')

    now = _utc_now_iso()
    provider_resp = None

    if not api_key:
        # Simulation path — record as simulated and return success
        try:
            execute_sql("INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, ?)", (target_email, subject, 'simulated', 'no_resend_key', now), commit=True)
        except Exception:
            logger.debug('delivery_agent_send: failed to write simulated delivery log', exc_info=True)
        logger.warning(f"Simulation: would have sent to {target_email} (RESEND_API_KEY missing)")
        return True

    # Real send via Resend
    headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}
    payload = {
        'from': sender,
        'to': target_email,
        'subject': subject,
        'html': html_content,
    }
    try:
        r = requests.post('https://api.resend.com/emails', headers=headers, json=payload, timeout=15)
        ok = r.status_code in (200, 201)
        provider_resp = f'{r.status_code}:{(r.text or "")[:800]}'
        status = 'sent' if ok else 'failed'
        try:
            execute_sql("INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, ?)", (target_email, subject, status, provider_resp, now), commit=True)
        except Exception:
            logger.debug('delivery_agent_send: failed to record delivery log', exc_info=True)
        return ok
    except Exception as e:
        try:
            execute_sql("INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, ?)", (target_email, subject, 'error', str(e)[:800], now), commit=True)
        except Exception:
            logger.debug('delivery_agent_send: failed to record error log', exc_info=True)
        logger.error('delivery_agent_send: send failed: %s', e)
        return False


# Routes
@app.route('/')
def index():
    try:
        return send_from_directory(app.root_path, 'index.html')
    except Exception:
        return send_from_directory(os.path.join(app.root_path, 'templates'), 'index.html')

@app.route('/api/health')
def api_health():
    # Lightweight health check used by load balancers and diagnostics.
    try:
        return jsonify({'ok': True, 'status': MASTER_STATUS, 'engine': ENGINE_STATE, 'db_path': DB_PATH}), 200
    except Exception:
        return jsonify({'ok': False}), 500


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


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        email = (request.form.get('email') or '').strip().lower()
        tier = request.form.get('tier', 'premium')
        if email:
            try:
                execute_sql("INSERT OR IGNORE INTO subscribers (email, status, plan) VALUES (?, 'pending', ?)", (email, tier), commit=True)
            except Exception:
                logger.debug('Failed to upsert subscriber from /signup', exc_info=True)
        square_links = {
            'starter': 'https://checkout.square.site/merchant/STARTER-LINK-HERE',
            'standard': 'https://checkout.square.site/merchant/STANDARD-LINK-HERE',
            'premium': 'https://checkout.square.site/merchant/PREMIUM-LINK-HERE'
        }
        return redirect(square_links.get(tier, square_links['premium']))
    return render_template('signup.html')


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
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
        return jsonify({"error": "Email required"}), 400
    expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    plan = f'Free Trial (Expires: {expiry})'
    preferred_topic = _safe_strip(data.get('preferred_topic') or data.get('topic') or '') or 'General'
    now = _utc_now_iso()
    try:
        existing = fetch_one('SELECT id FROM subscribers WHERE email = ?', (email,))
        if existing:
            execute_sql('UPDATE subscribers SET plan = ?, last_engaged = ?, topic_preference = ? WHERE email = ?', (plan, now, preferred_topic, email), commit=True)
        else:
            execute_sql('INSERT INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference) VALUES (?, ?, ?, ?, ?, ?)', (email, plan, now, now, 'trial', preferred_topic), commit=True)
        # Build and send a secure unlock email via the delivery bridge (preferred).
        email_sent = False
        try:
            # Try to find the next available issue for the requested topic
            row = fetch_one('SELECT id FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1', (preferred_topic,))
            article_id = int(list(row.values())[0]) if row else None
        except Exception:
            article_id = None

        token = ''
        if article_id:
            try:
                token = base64.urlsafe_b64encode(f"{email}|{article_id}".encode('utf-8')).decode('utf-8')
            except Exception:
                token = ''

        subject = 'Action Required: Unlock My Edition'
        unlock_url = f'/api/unlock-edition?token={token}&accepted_terms=true' if token else '/api/unlock-edition'
        html_body = f"<p>Unlock My Edition for <strong>{preferred_topic}</strong></p><p><a href=\"{unlock_url}\">Unlock My Edition</a></p>"

        try:
            email_sent = delivery_agent_send(email, subject, html_body)
        except Exception:
            logger.debug('delivery_agent_send failed', exc_info=True)

        return jsonify({'ok': True, 'email': email, 'plan': plan, 'email_sent': bool(email_sent)}), 200
    except Exception as e:
        logger.exception('start-trial failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500


@app.route('/api/stats', methods=['GET', 'OPTIONS'])
def api_stats():
    # Stub to silence frontend polling 404s
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'subscribers': 0, 'active_users': 0, 'status': 'online'}), 200


@app.route('/api/office/theme', methods=['GET', 'OPTIONS'])
def api_office_theme():
    # Stub to silence theme polling 404s
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'theme': OFFICE_THEME}), 200


@app.route('/api/storefront-preview', methods=['GET', 'OPTIONS'])
def api_storefront_preview():
    # Stub to silence preview polling 404s
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200
    return jsonify({'html': '<p>Preview unavailable</p>'}), 200


@app.route('/api/billing/simulate-frontend', methods=['POST', 'OPTIONS'])
def api_billing_simulate_frontend():
    if request.method == 'OPTIONS':
        return make_response('', 200)
    try:
        payload = request.get_json(silent=True) or {}
    except Exception:
        payload = {}
    email = (payload.get('email') or '').strip().lower()
    tier = (payload.get('tier') or payload.get('plan') or 'premium').strip().lower()
    if email != 'uubjin@gmail.com':
        return jsonify({'error': 'unauthorized', 'reason': 'simulator restricted'}), 403
    plan = tier
    now = _utc_now_iso()
    try:
        existing = fetch_one('SELECT id FROM subscribers WHERE email = ?', (email,))
        if existing:
            execute_sql('UPDATE subscribers SET plan = ?, status = ?, last_engaged = ?, verified_at = ? WHERE email = ?', (plan, 'active', now, now, email), commit=True)
        else:
            execute_sql('INSERT INTO subscribers (email, plan, join_date, last_engaged, status, verified_at) VALUES (?, ?, ?, ?, ?, ?)', (email, plan, now, now, 'active', now), commit=True)
        return jsonify({'ok': True, 'simulated': True, 'email': email, 'plan': plan, 'new_plan': plan}), 200
    except Exception as e:
        logger.exception('simulate-frontend failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500


# Ensure basic DB tables exist at import time for WSGI deployments (like Render)
try:
    ensure_basic_tables()
    logger.info('Successfully auto-initialized basic tables on import.')
except Exception as e:
    logger.error(f'Failed to auto-init basic tables on import: {e}')

if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))
