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
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session, send_file
from flask_cors import CORS
<<<<<<< HEAD
import functools
import logging

# Basic logger
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('silvius')

# Initialize DB path from env
=======
import functools

# Initialize DB path from env
>>>>>>> a2539a9b8204dfd38f5d8d81c2c882e6747752f4
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')
<<<<<<< HEAD

# App and defaults
app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'default-dev-secret-do-not-use-in-production')

=======
_DB_PATH = DB_PATH

>>>>>>> a2539a9b8204dfd38f5d8d81c2c882e6747752f4
MASTER_STATUS = 'active'
ENGINE_STATE = 'ONLINE'
DIVISION_STATUS = {'6': 'active', '2': 'active', '9': 'active'}
FACTORY_ENABLED = True
OFFICE_THEME = (os.environ.get('OFFICE_THEME') or 'General Market Radar').strip() or 'General Market Radar'
<<<<<<< HEAD
=======

LAST_UPDATE = {
    'timestamp': datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'),
    'sender': 'system',
    'message': 'System initialized',
}
>>>>>>> a2539a9b8204dfd38f5d8d81c2c882e6747752f4

app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'default-dev-secret-do-not-use-in-production')

<<<<<<< HEAD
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
    """Create minimal required tables if missing."""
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
            auto_approved INTEGER,
            notes TEXT,
            checked_at TEXT,
            approved_at TEXT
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


def current_admin_api_key():
    return (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY') or '').strip()
=======
def _utc_now_iso():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
>>>>>>> a2539a9b8204dfd38f5d8d81c2c882e6747752f4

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
        return [dict(row) for row in rows]

def scalar(query, params=()):
    row = query_sql(query, params, one=True)
    if row:
        return list(row.values())[0]
    return None


<<<<<<< HEAD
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
    try:
        rows = query_sql(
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
        article_id = row['id'] if isinstance(row, dict) and 'id' in row else row[0]
        topic = row['topic'] if isinstance(row, dict) and 'topic' in row else row[1]
        html_blob = row['finished_newsletter'] if isinstance(row, dict) and 'finished_newsletter' in row else row[2]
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


def _extract_title_from_html(html_blob):
    if not html_blob:
        return ''
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html_blob, flags=re.I | re.S)
    if m:
        return re.sub(r'<[^>]+>', '', m.group(1)).strip()
    m = re.search(r"<title[^>]*>(.*?)</title>", html_blob, flags=re.I | re.S)
    if m:
        return re.sub(r'<[^>]+>', '', m.group(1)).strip()
    return ''


def move_links_to_bottom(html_content):
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(str(html_content or ''), 'html.parser')
        links = []
        for a in soup.find_all('a'):
            href = a.get('href') or ''
            text = a.get_text(separator=' ', strip=True) or href
            if href:
                links.append({'text': text, 'href': href})
            span = soup.new_tag('span')
            span.string = text
            a.replace_with(span)
        if links:
            footer = soup.new_tag('div')
            footer['style'] = 'font-size:0.65rem; opacity:0.45; margin-top:18px; border-top:1px solid rgba(255,255,255,0.03); padding-top:8px;'
            caption = soup.new_tag('div')
            caption.string = 'Primary source citations (for legal):'
            caption['style'] = 'font-family: monospace; font-size:0.65rem; color: inherit; margin-bottom:6px;'
            footer.append(caption)
            ol = soup.new_tag('ol')
            ol['style'] = 'margin:0;padding-left:18px;'
            for idx, l in enumerate(links, start=1):
                li = soup.new_tag('li')
                li.string = f"{idx}. {l['text']} — {l['href']}"
                li['style'] = 'font-family: monospace; font-size:0.65rem; color: inherit; margin-bottom:4px;'
                ol.append(li)
            footer.append(ol)
            try:
                body = soup.body or soup
                body.append(footer)
            except Exception:
                soup.append(footer)
        return str(soup)
    except Exception:
        return re.sub(r"\s(href)\s*=\s*([\"'])[^")], '', str(html_content or ''), flags=re.I)


def sanitize_newsletter_html(html_content):
    content = str(html_content or '')
    if not content:
        return ''
    content = re.sub(r'(?is)<script[^>]*>.*?</script>', '', content)
    content = re.sub(r'(?is)<style[^>]*>.*?</style>', '', content)
    content = re.sub(r'\son\w+\s*=\s*(\"|\').*?\1', '', content)
    content = move_links_to_bottom(content)
    try:
        import bleach
        allowed_tags = ['article', 'blockquote', 'br', 'div', 'em', 'h1', 'h2', 'h3', 'hr', 'img', 'li', 'ol', 'p', 'section', 'span', 'strong', 'sub', 'sup', 'ul']
        allowed_attrs = {'*': ['class', 'style', 'id'], 'div': ['class', 'style', 'id', 'data-src'], 'span': ['class', 'style'], 'img': ['src', 'alt', 'title', 'width', 'height', 'style']}
        cleaned = bleach.clean(content, tags=allowed_tags, attributes=allowed_attrs, protocols=['http', 'https', 'mailto', 'data'], strip=True)
        return cleaned.strip()
    except Exception:
        return content.strip()


def generate_article_batch(topic):
    # Placeholder: return empty list to avoid accidental inserts during cleanup
    return []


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


def delivery_agent_send(target_email, subject, html_content):
    logger = logging.getLogger(__name__)
    state = _delivery_runtime_state()
    api_key = current_resend_api_key() or ''
    allow_sim = bool(state['simulation_allowed'])
    safe_email = str(target_email or '').strip()
    if not safe_email or '@' not in safe_email:
        logger.warning('Delivery aborted: invalid target email provided: %r', target_email)
        return False
    if not api_key:
        if allow_sim:
            try:
                execute_sql(
                    "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                    (target_email, subject, 'simulated', 'no_resend_key'),
                    commit=True,
                )
            except Exception:
                logger.debug("Failed to write simulated delivery log", exc_info=True)
            return True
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
        try:
            safe_provider_resp = re.sub(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', '[redacted-email]', provider_resp)[:1000]
        except Exception:
            safe_provider_resp = (provider_resp or '')[:1000]
        ok = 200 <= int(getattr(response, 'status_code', 0)) < 300
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (target_email, subject, 'sent' if ok else 'failed', safe_provider_resp),
                commit=True,
            )
        except Exception:
            logger.debug('Failed to write provider delivery log', exc_info=True)
        return ok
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


# Routes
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
        return jsonify({'ok': True, 'email': email, 'plan': plan}), 200
    except Exception as e:
        logger.exception('start-trial failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500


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


if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))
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
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session, send_file
from flask_cors import CORS
import functools
import logging

# Basic logger
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('silvius')

# Initialize DB path from env
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')

# App and defaults
app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'default-dev-secret-do-not-use-in-production')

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
    """Create minimal required tables if missing."""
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
            auto_approved INTEGER,
            notes TEXT,
            checked_at TEXT,
            approved_at TEXT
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


=======
>>>>>>> a2539a9b8204dfd38f5d8d81c2c882e6747752f4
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
        'notes': 'Curated digest mode active. Keep attribution visible, avoid verbatim republiclation, and prefer house visuals over publisher-owned images.',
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


<<<<<<< HEAD
def backfill_missing_legal_reviews(limit=200):
    try:
        rows = query_sql(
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
=======
# --- rest of file preserved ---
>>>>>>> a2539a9b8204dfd38f5d8d81c2c882e6747752f4

<<<<<<< HEAD
    created = 0
    for row in rows:
        article_id = row['id'] if isinstance(row, dict) and 'id' in row else row[0]
        topic = row['topic'] if isinstance(row, dict) and 'topic' in row else row[1]
        html_blob = row['finished_newsletter'] if isinstance(row, dict) and 'finished_newsletter' in row else row[2]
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
=======
>>>>>>> a2539a9b8204dfd38f5d8d81c2c882e6747752f4

<<<<<<< HEAD

def _extract_title_from_html(html_blob):
    if not html_blob:
        return ''
    m = re.search(r"<h1[^>]*>(.*?)</h1>", html_blob, flags=re.I | re.S)
    if m:
        return re.sub(r'<[^>]+>', '', m.group(1)).strip()
    m = re.search(r"<title[^>]*>(.*?)</title>", html_blob, flags=re.I | re.S)
    if m:
        return re.sub(r'<[^>]+>', '', m.group(1)).strip()
    return ''


def move_links_to_bottom(html_content):
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(str(html_content or ''), 'html.parser')
        links = []
        for a in soup.find_all('a'):
            href = a.get('href') or ''
            text = a.get_text(separator=' ', strip=True) or href
            if href:
                links.append({'text': text, 'href': href})
            span = soup.new_tag('span')
            span.string = text
            a.replace_with(span)
        if links:
            footer = soup.new_tag('div')
            footer['style'] = 'font-size:0.65rem; opacity:0.45; margin-top:18px; border-top:1px solid rgba(255,255,255,0.03); padding-top:8px;'
            caption = soup.new_tag('div')
            caption.string = 'Primary source citations (for legal):'
            caption['style'] = 'font-family: monospace; font-size:0.65rem; color: inherit; margin-bottom:6px;'
            footer.append(caption)
            ol = soup.new_tag('ol')
            ol['style'] = 'margin:0;padding-left:18px;'
            for idx, l in enumerate(links, start=1):
                li = soup.new_tag('li')
                li.string = f"{idx}. {l['text']} — {l['href']}"
                li['style'] = 'font-family: monospace; font-size:0.65rem; color: inherit; margin-bottom:4px;'
                ol.append(li)
            footer.append(ol)
            try:
                body = soup.body or soup
                body.append(footer)
            except Exception:
                soup.append(footer)
        return str(soup)
    except Exception:
        return re.sub(r"\s(href)\s*=\s*([\"'])[^")], '', str(html_content or ''), flags=re.I)


def sanitize_newsletter_html(html_content):
    content = str(html_content or '')
    if not content:
        return ''
    content = re.sub(r'(?is)<script[^>]*>.*?</script>', '', content)
    content = re.sub(r'(?is)<style[^>]*>.*?</style>', '', content)
    content = re.sub(r'\son\w+\s*=\s*(\"|\').*?\1', '', content)
    content = move_links_to_bottom(content)
    try:
        import bleach
        allowed_tags = ['article', 'blockquote', 'br', 'div', 'em', 'h1', 'h2', 'h3', 'hr', 'img', 'li', 'ol', 'p', 'section', 'span', 'strong', 'sub', 'sup', 'ul']
        allowed_attrs = {'*': ['class', 'style', 'id'], 'div': ['class', 'style', 'id', 'data-src'], 'span': ['class', 'style'], 'img': ['src', 'alt', 'title', 'width', 'height', 'style']}
        cleaned = bleach.clean(content, tags=allowed_tags, attributes=allowed_attrs, protocols=['http', 'https', 'mailto', 'data'], strip=True)
        return cleaned.strip()
    except Exception:
        return content.strip()


def generate_article_batch(topic):
    # Placeholder: return empty list to avoid accidental inserts during cleanup
    return []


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


def delivery_agent_send(target_email, subject, html_content):
    logger = logging.getLogger(__name__)
    state = _delivery_runtime_state()
    api_key = current_resend_api_key() or ''
    allow_sim = bool(state['simulation_allowed'])
    safe_email = str(target_email or '').strip()
    if not safe_email or '@' not in safe_email:
        logger.warning('Delivery aborted: invalid target email provided: %r', target_email)
        return False
    if not api_key:
        if allow_sim:
            try:
                execute_sql(
                    "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                    (target_email, subject, 'simulated', 'no_resend_key'),
                    commit=True,
                )
            except Exception:
                logger.debug("Failed to write simulated delivery log", exc_info=True)
            return True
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
        try:
            safe_provider_resp = re.sub(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', '[redacted-email]', provider_resp)[:1000]
        except Exception:
            safe_provider_resp = (provider_resp or '')[:1000]
        ok = 200 <= int(getattr(response, 'status_code', 0)) < 300
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                (target_email, subject, 'sent' if ok else 'failed', safe_provider_resp),
                commit=True,
            )
        except Exception:
            logger.debug('Failed to write provider delivery log', exc_info=True)
        return ok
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


# Routes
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
        return jsonify({'ok': True, 'email': email, 'plan': plan}), 200
    except Exception as e:
        logger.exception('start-trial failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500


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


if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))

=======
>>>>>>> a2539a9b8204dfd38f5d8d81c2c882e6747752f4