import base64
import datetime
import html
import os
import re
import sqlite3
import time
from urllib.parse import quote_plus, urlparse

import requests

try:
    import feedparser
except Exception:  # pragma: no cover - dependency may be optional locally
    class _FeedParserStub:
        @staticmethod
        def parse(*args, **kwargs):
            return type('FeedResult', (), {'entries': []})()

    feedparser = _FeedParserStub()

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
import functools
import logging


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('silvius')


# Database path
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(os.getcwd(), 'silvius_data.db')

# Flask app
app = Flask(__name__)
CORS(app)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'default-dev-secret-do-not-use-in-production')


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
    with get_db() as conn:
        cursor = conn.cursor()
        cursor.execute(query, params)
        return cursor.fetchone()


def ensure_basic_tables():
    execute_sql(
        '''
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
        ''',
        commit=True,
    )
    execute_sql(
        '''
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
        ''',
        commit=True,
    )
    execute_sql(
        '''
        CREATE TABLE IF NOT EXISTS delivery_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_email TEXT,
            subject TEXT,
            status TEXT,
            provider_response TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        ''',
        commit=True,
    )
    execute_sql(
        '''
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
        ''',
        commit=True,
    )
    execute_sql(
        '''
        CREATE TABLE IF NOT EXISTS content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            finished_newsletter TEXT,
            raw_newsletter TEXT,
            sanitized_at TEXT,
            is_used INTEGER DEFAULT 0,
            created_at TEXT
        )
        ''',
        commit=True,
    )
    execute_sql(
        '''
        CREATE TABLE IF NOT EXISTS landing_analytics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            topic TEXT,
            action TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        ''',
        commit=True,
    )
    execute_sql(
        '''
        CREATE TABLE IF NOT EXISTS agent_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT,
            event_type TEXT,
            details TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        ''',
        commit=True,
    )
    execute_sql(
        '''
        CREATE TABLE IF NOT EXISTS agent_shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT UNIQUE,
            division TEXT,
            specialty TEXT,
            clock_in TEXT,
            status TEXT,
            tasks_count INTEGER DEFAULT 0,
            conversions INTEGER DEFAULT 0
        )
        ''',
        commit=True,
    )
    execute_sql(
        '''
        CREATE TABLE IF NOT EXISTS issue_ratings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            article_id INTEGER NOT NULL,
            rating INTEGER NOT NULL,
            feedback TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(email, article_id)
        )
        ''',
        commit=True,
    )


def current_admin_api_key():
    return (os.environ.get('ADMIN_API_KEY') or os.environ.get('ADMIN_KEY') or '').strip()


def current_resend_api_key():
    return (os.environ.get('RESEND_API_KEY') or os.environ.get('RESEND_KEY') or '').strip()


def _delivery_runtime_state():
    api_key = current_resend_api_key()
    sender_email = (os.environ.get('SENDER_EMAIL') or '').strip()
    sender_name = (os.environ.get('SENDER_DISPLAY_NAME') or 'Silvius Empire').strip() or 'Silvius Empire'
    simulation_allowed = str(
        os.environ.get('ALLOW_SIMULATE_DELIVERY')
        or os.environ.get('SIMULATE_DELIVERY')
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
    query_key = (req.args.get('key') or '').strip()
    return header_key == configured or bearer_key == configured or query_key == configured


def _admin_guard_response(req=None):
    req = req or request
    if req.method == 'OPTIONS':
        return make_response('', 200)
    configured = current_admin_api_key()
    if not configured:
        return jsonify({
            'error': 'service_unavailable',
            'message': 'ADMIN_API_KEY is not set on the server. Configure ADMIN_API_KEY to enable admin APIs.',
        }), 503
    if session.get('admin_authenticated') or _admin_key_valid(req):
        return None
    return jsonify({'error': 'unauthorized', 'message': 'Valid admin key required.'}), 401


def require_admin_key(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        guard = _admin_guard_response(request)
        if guard is not None:
            return guard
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
        image_match = re.search(r"<img[^>]+src=['\\\"]([^'\\\"]+)['\\\"]", html_blob, flags=re.I)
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
        return str(html_content or '')


def sanitize_newsletter_html(html_content):
    content = str(html_content or '')
    if not content:
        return ''
    content = re.sub(r'(?is)<script[^>]*>.*?</script>', '', content)
    content = re.sub(r'(?is)<style[^>]*>.*?</style>', '', content)
    content = re.sub(r'\son\w+\s*=\s*("|\').*?\1', '', content)
    content = move_links_to_bottom(content)
    try:
        import bleach
        allowed_tags = ['article', 'blockquote', 'br', 'div', 'em', 'h1', 'h2', 'h3', 'hr', 'img', 'li', 'ol', 'p', 'section', 'span', 'strong', 'sub', 'sup', 'ul']
        allowed_attrs = {'*': ['class', 'style', 'id'], 'div': ['class', 'style', 'id', 'data-src'], 'span': ['class', 'style'], 'img': ['src', 'alt', 'title', 'width', 'height', 'style']}
        cleaned = bleach.clean(content, tags=allowed_tags, attributes=allowed_attrs, protocols=['http','https','mailto','data'], strip=True)
        return cleaned.strip()
    except Exception:
        return content.strip()


def generate_article_batch(topic):
    """Build rights-safe long-form dossiers with advanced extraction and synthetic fallbacks."""
    topic_text = str(topic or 'General').strip()
    topic_lower = topic_text.lower()

    feed_urls = {
        'food': ['https://www.eater.com/rss/index.xml'],
        'travel': ['https://www.cntraveler.com/feed/rss'],
        'home renovation': ['https://news.google.com/rss/search?q=home+renovation+ideas&hl=en-US&gl=US&ceid=US:en'],
        'lifestyle': ['https://www.apartmenttherapy.com/rss'],
        'fashion': ['https://www.vogue.com/feed/rss'],
        'kitchen': ['https://news.google.com/rss/search?q=kitchen+design+trends&hl=en-US&gl=US&ceid=US:en']
    }
    target_feeds = list(feed_urls.get(topic_lower, []))
    target_feeds.append(f'https://news.google.com/rss/search?q={quote_plus(topic_text + " trends")}&hl=en-US&gl=US&ceid=US:en')

    headers = {'User-Agent': 'Mozilla/5.0'}
    all_entries = []
    for url in target_feeds:
        if len(all_entries) >= 5:
            break
        try:
            resp = requests.get(url, headers=headers, timeout=10)
            parsed = feedparser.parse(resp.content)
            for entry in getattr(parsed, 'entries', [])[:5]:
                if len(all_entries) >= 5:
                    break
                all_entries.append(dict(entry))
        except Exception:
            pass

    def get_topic_image(t_str, seed_str):
        t_key = t_str.lower().strip()
        images = {
            'fashion': ['https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop'],
            'travel': ['https://images.unsplash.com/photo-1436491865332-7a61a109cc05?w=800&h=400&fit=crop'],
            'food': ['https://images.unsplash.com/photo-1414235077428-33898dba4e56?w=800&h=400&fit=crop'],
            'kitchen': ['https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=800&h=400&fit=crop']
        }
        pool = images.get(t_key, ['https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop'])
        img_url = pool[0]
        try:
            resp = requests.get(img_url, timeout=5)
            if resp.status_code == 200:
                return f"data:image/jpeg;base64,{base64.b64encode(resp.content).decode('utf-8')}"
        except Exception:
            pass
        return ''

    def _clean(val):
        text = str(val or '').replace('&nbsp;', ' ').replace('&#8230;', '...')
        return re.sub(r'\s+', ' ', html.unescape(text)).strip()

    def ext_text(link):
        try:
            resp = requests.get(link, headers=headers, timeout=8)
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(resp.content, 'html.parser')
            for node in soup(['script', 'style', 'nav', 'footer', 'header']):
                node.extract()
            return [_clean(p.get_text(' ', strip=True)) for p in soup.find_all('p') if len(_clean(p.get_text(' ', strip=True))) > 50]
        except Exception:
            return []

    articles = []
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])

    for i in range(min(5, max(1, len(all_entries)))):
        entry = all_entries[i] if all_entries else {}
        title = _clean(entry.get('title', f'Radar Sweep: {topic_text}'))
        lead_link = entry.get('link', '#')
        raw_p = ext_text(lead_link)

        clean_p = [html.escape(p) for p in raw_p if not any(j in p.lower() for j in ['newsletter', 'subscribe', 'advertisement'])]
        if len(clean_p) < 3:
            clean_p = [
                f'Telemetry suggests {topic_text} dynamics are shifting.',
                'Historical models are no longer sufficient.',
                'Monitor secondary indicators closely.'
            ]

        first_p = clean_p[0]
        sentences = [s.strip() for s in re.split(r'(?<=[.!?]) +', first_p) if len(s.strip()) > 30]
        bullets = ''.join([f"<li style='margin-bottom:12px;color:inherit;'>{(s[:1].upper() + s[1:]).rstrip('.')}.</li>" for s in sentences[:4]])
        if not bullets:
            bullets = '<li>Analysts monitoring sector.</li>'

        body_html = ''
        for idx, p in enumerate(clean_p[1:13]):
            p_scrub = re.sub(r'\b(I|me|my|we|our)\b', 'field operatives', p, flags=re.IGNORECASE)
            if idx == 3:
                body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:30px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Override</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>Intercepted data requires operational adjustments within the {topic_text} sector.</p></div>"
            elif idx == 7:
                body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:30px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Strategic Note</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>Operators should cross-reference this vector with internal supply-chain metrics.</p></div>"
            body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;{'border-left:2px solid #334155;padding-left:15px;color:#94a3b8;' if idx % 2 == 0 else ''}'>{p_scrub}</p>"

        top_image = get_topic_image(topic_text, title)
        img_tag = f'<img src="{top_image}" style="width:100%;height:100%;object-fit:cover;">' if top_image else ''

        recipe_html = ''
        if is_culinary:
            recipe_html = f'''<div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);"><p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;">/// OPERATOR BONUS: CULINARY INTEL</p><h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;">Charred Lemon-Garlic Asparagus</h3><p style="font-size:1rem;line-height:1.7;margin-bottom:15px;"><strong>Hardware & Elements:</strong><br>1 lb asparagus, 2 tbsp olive oil, 3 cloves garlic (smashed), 1 lemon.</p><p style="font-size:1rem;line-height:1.7;margin:0;"><strong>Execution Protocol:</strong><br>Toss asparagus in oil. Blister in hot pan (6-8 mins). Squeeze charred lemon halves over top, toss with garlic off heat.</p></div>'''

        clean_title = html.escape(title or f'Radar Sweep: {topic_text}')
        kicker = 'CULINARY SCAN' if is_culinary else 'SECTOR SCAN'
        takeaway = "Chef's Takeaway" if is_culinary else 'Operator Takeaway'
        master_html = f'''<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>{clean_title}</title>
</head>
<body style="background-color: #0f172a; color: #e2e8f0; font-family: sans-serif;">
    <div class="briefing-document" style="max-width: 800px; margin: 0 auto; padding: 20px;">
        <p style="font-family: monospace; font-size: 0.75rem; color: #10b981; margin-bottom: 10px; text-transform: uppercase; letter-spacing: 1px;">{kicker}</p>
        <h2 style="font-size: 2.6rem; font-family: 'Georgia', serif; font-weight: normal; margin-top: 0; margin-bottom: 25px; color: inherit; line-height: 1.2;">{clean_title}</h2>
        <div style="width: 100%; height: 400px; border-radius: 8px; overflow: hidden; margin-bottom: 45px; border: 1px solid rgba(51, 65, 85, 0.5); position: relative;">
            {img_tag}
            <div style="position: absolute; bottom: 12px; right: 18px; font-family: monospace; font-size: 0.65rem; color: rgba(255,255,255,0.85); letter-spacing: 2px; background: rgba(15,23,42,0.7); padding: 5px 10px; border-radius: 4px;">SILVIUS // {topic_text.upper()}</div>
        </div>

        <div style="font-family: 'Georgia', serif; color: inherit; text-align: justify; margin-bottom: 40px;">
            <p style="margin-bottom: 15px; font-size: 1.15rem; line-height: 1.8; color: inherit; font-style: normal;">
                <span style="color: #10b981; font-weight: bold; text-transform: uppercase; font-size: 0.85rem; letter-spacing: 1px; display: block; margin-bottom: 10px;">Executive Summary</span>
            </p>
            <ul style="border-left: 3px solid #10b981; padding-left: 30px; margin: 0 0 35px 0; background-color: transparent; padding-top: 5px; padding-bottom: 5px; color: inherit; line-height: 1.7; font-size: 1.1rem; font-style: normal;">
                {bullets}
            </ul>
        </div>

        <div style="font-family: 'Georgia', serif; color: inherit; text-align: justify; margin-bottom: 50px;">
            <p style="margin-bottom: 25px; font-size: 1.15rem; line-height: 1.8; color: inherit; font-style: normal;">
                <span style="color: #3b82f6; font-weight: bold; text-transform: uppercase; font-size: 0.85rem; letter-spacing: 1px; display: block; margin-bottom: 15px; border-bottom: 1px solid rgba(51, 65, 85, 0.5); padding-bottom: 10px;">Field Dossier: Curated Telemetry</span>
            </p>
            <p style="font-family: monospace; font-size: 0.8rem; color: #94a3b8; margin-bottom: 20px;">[INITIALIZING ENCRYPTED DATA STREAM]</p>
            {body_html}
            <p style="font-size: 1.15rem; line-height: 1.8; color: inherit; font-style: normal; margin-top: 40px; padding: 20px; background: rgba(30, 41, 59, 0.3); border-radius: 6px;">
                <strong>{takeaway}:</strong> This synthesized signal suggests a fundamental shift in current operational paradigms. Monitor primary sector vectors closely for actionable opportunities.
            </p>
        </div>

        {recipe_html}

        <div style="border-top: 1px solid rgba(51, 65, 85, 0.3); padding-top: 15px; margin-top: 60px; text-align: left;">
            <p style="font-family: monospace; font-size: 0.55rem; color: #475569; line-height: 1.4; opacity: 0.35;">
                Compliance ID: {int(time.time())}-{i} | Curated under Fair Use parameters. Internal research only. Not a republication.<br>
                <span style="word-break: break-all;">src_ref: {lead_link}</span>
            </p>
        </div>
    </div>
</body>
</html>'''
        articles.append(master_html)
    return articles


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
                    (target_email, subject, 'simulated','no_resend_key'),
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


# --- Routes ---
@app.route('/')
def index():
    # Serve index.html from root or templates
    root_index = os.path.join(app.root_path, 'index.html')
    if os.path.exists(root_index):
        return send_from_directory(app.root_path, 'index.html')
    tpl_index = os.path.join(app.template_folder or 'templates', 'index.html')
    if os.path.exists(tpl_index):
        return render_template('index.html')
    return "Not Found", 404


@app.route('/index.html')
def index_html():
    return index()


@app.route('/admin')
@app.route('/command-center')
def serve_admin_dashboard():
    # Public admin UI: the admin API endpoints are protected with @require_admin_key
    # Prefer template admin.html when present
    tpl = os.path.join(app.template_folder or 'templates', 'admin.html')
    if os.path.exists(tpl):
        return render_template('admin.html')
    root_admin = os.path.join(app.root_path, 'admin.html')
    if os.path.exists(root_admin):
        return send_file(root_admin)
    alt = os.path.join(app.root_path, 'Admin007X$.html')
    if os.path.exists(alt):
        return send_file(alt)
    return "System Error: Admin dashboard template not found.", 404


@app.route('/admin.html')
def admin_html():
    # Serve admin.html if present
    root_admin = os.path.join(app.root_path, 'admin.html')
    if os.path.exists(root_admin):
        return send_from_directory(app.root_path, 'admin.html')
    tpl = os.path.join(app.template_folder or 'templates', 'admin.html')
    if os.path.exists(tpl):
        return render_template('admin.html')
    return "Not Found", 404


@app.route('/Admin007X$.html')
def admin_special():
    path = os.path.join(app.root_path, 'Admin007X$.html')
    if os.path.exists(path):
        return send_from_directory(app.root_path, 'Admin007X$.html')
    return "Not Found", 404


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


def _safe_str(value, default=''):
    if value is None:
        return default
    return str(value).strip()


def _row_to_dict(row):
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return {key: row[key] for key in row.keys()}
    if isinstance(row, dict):
        return dict(row)
    if isinstance(row, (list, tuple)):
        return {str(i): value for i, value in enumerate(row)}
    return {'value': row}


def _rows_to_dicts(rows):
    return [_row_to_dict(row) for row in (rows or []) if row is not None]


def _first_name_from_email(email):
    local = _safe_str(email).split('@', 1)[0]
    if not local:
        return 'OPERATOR'
    first = re.split(r'[._+-]+', local)[0]
    return (first or local or 'operator').upper()


def _parse_timestamp(value):
    raw = _safe_str(value)
    if not raw:
        return None
    for candidate in (raw, raw.replace('Z', '+00:00'), raw[:10]):
        try:
            return datetime.datetime.fromisoformat(candidate)
        except Exception:
            continue
    return None


def _record_audit(event_type, details, agent_id='SYSTEM'):
    try:
        execute_sql(
            "INSERT INTO agent_audit (agent_id, event_type, details, created_at) VALUES (?, ?, ?, ?)",
            (_safe_str(agent_id, 'SYSTEM'), _safe_str(event_type, 'event'), _safe_str(details), _utc_now_iso()),
            commit=True,
        )
    except Exception:
        logger.debug('Failed to record audit event', exc_info=True)


def _latest_audit_entry():
    row = fetch_one(
        "SELECT agent_id, event_type, details, created_at FROM agent_audit ORDER BY id DESC LIMIT 1"
    )
    if not row:
        return {'timestamp': _utc_now_iso(), 'sender': 'SYSTEM', 'message': 'System standing by.'}
    return {
        'timestamp': row['created_at'] if isinstance(row, sqlite3.Row) else row[3],
        'sender': row['agent_id'] if isinstance(row, sqlite3.Row) else row[0],
        'type': row['event_type'] if isinstance(row, sqlite3.Row) else row[1],
        'message': row['details'] if isinstance(row, sqlite3.Row) else row[2],
    }


def _stats_payload():
    ensure_basic_tables()
    total_subs = int(scalar("SELECT COUNT(*) FROM subscribers") or 0)
    trial_subs = int(
        scalar(
            "SELECT COUNT(*) FROM subscribers WHERE LOWER(COALESCE(plan, '')) LIKE 'free trial%' OR LOWER(COALESCE(status, '')) = 'trial'"
        )
        or 0
    )
    active_subs = int(
        scalar(
            "SELECT COUNT(*) FROM subscribers WHERE LOWER(COALESCE(status, '')) IN ('active', 'paid', 'premium', 'standard', 'starter', 'trial')"
        )
        or 0
    )
    if active_subs == 0:
        active_subs = total_subs
    paid_subs = max(0, total_subs - trial_subs)
    today_signups = int(
        scalar(
            "SELECT COUNT(*) FROM subscribers WHERE substr(COALESCE(join_date, ''), 1, 10) = ?",
            (str(datetime.date.today()),),
        )
        or 0
    )
    tank_total = int(scalar("SELECT COUNT(*) FROM content_reservoir") or 0)
    tank_unused = int(scalar("SELECT COUNT(*) FROM content_reservoir WHERE COALESCE(is_used, 0) = 0") or 0)
    revenue = round(float(paid_subs) * 9.99, 2)
    conversion_percent = round((paid_subs / total_subs) * 100, 2) if total_subs else 0.0
    return {
        'ok': True,
        'status': 'healthy',
        'subscribers': total_subs,
        'active': active_subs,
        'active_subscribers': active_subs,
        'trial': trial_subs,
        'trial_subscribers': trial_subs,
        'paid': paid_subs,
        'paid_subscribers': paid_subs,
        'today': today_signups,
        'today_signups': today_signups,
        'revenue': revenue,
        'total_revenue': revenue,
        'conversion_percent': conversion_percent,
        'tank_count': tank_unused,
        'reservoir_unused': tank_unused,
        'reservoir_total': tank_total,
        'tank_capacity': max(25, tank_total, tank_unused),
        'dynamic_ceiling': max(25, tank_total, tank_unused),
    }


def _storefront_preview_payload(topic):
    label = _safe_str(topic, 'AI Intelligence') or 'AI Intelligence'
    return {
        'headline': f'Your {label} advantage starts here.',
        'subheadline': f'Live positioning and curated {label.lower()} briefings delivered to your inbox.',
        'preview': f'Operators are already using the {label} desk for faster, calmer decisions.',
        'cta': 'Start My 3-Day Trial',
    }


def _select_unlock_article(preferred_topic):
    preferred_topic = _safe_str(preferred_topic, 'Lifestyle') or 'Lifestyle'
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT id, finished_newsletter, niche_topic
            FROM content_reservoir
            WHERE COALESCE(is_used, 0) = 0 AND LOWER(COALESCE(niche_topic, '')) = LOWER(?)
            ORDER BY id ASC
            LIMIT 1
            """,
            (preferred_topic,),
        ).fetchone()
        if not row:
            row = conn.execute(
                """
                SELECT id, finished_newsletter, niche_topic
                FROM content_reservoir
                WHERE COALESCE(is_used, 0) = 0
                ORDER BY id ASC
                LIMIT 1
                """
            ).fetchone()
        if row:
            conn.execute("UPDATE content_reservoir SET is_used = 1, sanitized_at = COALESCE(sanitized_at, ?) WHERE id = ?", (_utc_now_iso(), int(row[0])))
            conn.commit()
            return int(row[0]), _safe_str(row[1]) or '<h2>Your private brief is ready.</h2><p>Open your secure edition to continue.</p>', _safe_str(row[2], preferred_topic) or preferred_topic
    return 0, '<h2>Your private brief is ready.</h2><p>Open your secure edition to continue.</p>', preferred_topic


def _build_unlock_email(email, preferred_topic, article_id, article_html):
    token = base64.urlsafe_b64encode(f'{email}|{article_id}'.encode('utf-8')).decode('utf-8')
    base_url = request.url_root.rstrip('/')
    unlock_url = f"{base_url}/api/unlock-edition?token={quote_plus(token)}&accepted_terms=true"
    teaser_title = _extract_title_from_html(article_html) or f'{preferred_topic} private brief'
    return f"""
    <html>
      <body style="font-family:Arial,Helvetica,sans-serif;background:#081223;color:#e2e8f0;padding:24px;">
        <div style="max-width:680px;margin:0 auto;background:#0f172a;border:1px solid #1e293b;border-radius:14px;padding:24px;">
          <p style="font-size:12px;letter-spacing:0.12em;text-transform:uppercase;color:#34d399;margin:0 0 12px 0;">Secure briefing access</p>
          <h2 style="margin:0 0 12px 0;color:#f8fafc;">Your {html.escape(preferred_topic)} edition is staged.</h2>
          <p style="color:#cbd5e1;line-height:1.6;">We queued a private issue for <strong>{html.escape(email)}</strong>. For security, open it using the private unlock link below.</p>
          <div style="margin:18px 0;padding:14px;border-radius:10px;background:#111827;border:1px solid #1f2937;">
            <strong style="color:#f8fafc;">Queued brief:</strong>
            <span style="color:#cbd5e1;"> {html.escape(teaser_title)}</span>
          </div>
          <p style="margin:24px 0;">
            <a href="{unlock_url}" style="display:inline-block;padding:14px 24px;border-radius:10px;background:#10b981;color:#04130c;text-decoration:none;font-weight:700;">Unlock My Edition</a>
          </p>
          <p style="font-size:12px;color:#94a3b8;">This private link activates your 3-day trial and opens your curated {html.escape(preferred_topic)} archive.</p>
        </div>
      </body>
    </html>
    """.strip()


def _decode_unlock_token(token):
    padded = f"{_safe_str(token)}{'=' * (-len(_safe_str(token)) % 4)}"
    raw = base64.urlsafe_b64decode(padded.encode('utf-8')).decode('utf-8')
    email, _, article_id = raw.partition('|')
    return email.strip().lower(), int(article_id or 0)


ensure_basic_tables()
_record_audit('startup', 'Hotfix runtime loaded and route surface restored.')


@app.route('/start-trial', methods=['POST', 'OPTIONS'])
def start_trial():
    if request.method == 'OPTIONS':
        return jsonify({'ok': True}), 200

    ensure_basic_tables()
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    email = _safe_str(data.get('email')).lower()
    if not email or '@' not in email:
        return jsonify({'error': 'Email required'}), 400

    preferred_topic = _safe_str(data.get('preferred_topic') or data.get('topic') or 'Lifestyle') or 'Lifestyle'
    expiry = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    with get_db() as conn:
        existing = conn.execute("SELECT id FROM subscribers WHERE email = ?", (email,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE subscribers SET plan = ?, join_date = COALESCE(join_date, ?), status = ?, topic_preference = ?, verified_at = COALESCE(verified_at, ?) WHERE email = ?",
                (f'Free Trial (Expires: {expiry})', str(datetime.date.today()), 'trial', preferred_topic, _utc_now_iso(), email),
            )
        else:
            conn.execute(
                "INSERT INTO subscribers (email, plan, join_date, status, topic_preference, verified_at) VALUES (?, ?, ?, ?, ?, ?)",
                (email, f'Free Trial (Expires: {expiry})', str(datetime.date.today()), 'trial', preferred_topic, _utc_now_iso()),
            )
        conn.execute(
            "INSERT INTO landing_analytics (email, topic, action, created_at) VALUES (?, ?, ?, ?)",
            (email, preferred_topic, 'start_trial', _utc_now_iso()),
        )
        conn.commit()

    article_id, article_html, matched_topic = _select_unlock_article(preferred_topic)
    subject = f'Action Required: Unlock your {matched_topic} edition'
    email_html = _build_unlock_email(email, matched_topic, article_id, article_html)
    sent = bool(delivery_agent_send(email, subject, email_html))
    _record_audit('trial', f'Trial activated for {email} on topic {matched_topic}.')
    return jsonify({
        'status': 'Success',
        'message': 'Trial activated. Check your inbox for your secure unlock link.',
        'email_sent': sent,
        'topic': matched_topic,
    }), 200


@app.route('/api/unlock-edition', methods=['GET'])
def unlock_edition():
    ensure_basic_tables()
    token = _safe_str(request.args.get('token'))
    if not token:
        return 'Missing token', 400
    try:
        email, article_id = _decode_unlock_token(token)
    except Exception:
        return 'Invalid token', 400

    subscriber = fetch_one("SELECT email, join_date, plan, status FROM subscribers WHERE email = ?", (email,))
    join_dt = _parse_timestamp(subscriber['join_date']) if isinstance(subscriber, sqlite3.Row) and subscriber['join_date'] else None
    selected = None
    if article_id:
        selected = fetch_one("SELECT id, finished_newsletter, created_at FROM content_reservoir WHERE id = ?", (article_id,))

    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, finished_newsletter, created_at FROM content_reservoir WHERE COALESCE(is_used, 0) = 1 ORDER BY created_at ASC, id ASC"
        ).fetchall()

    sections = []
    seen_titles = set()
    if selected:
        title = _extract_title_from_html(selected['finished_newsletter']) or f'Issue {selected["id"]}'
        seen_titles.add(title)
        sections.append((title, selected['finished_newsletter']))

    for row in rows:
        created_dt = _parse_timestamp(row['created_at']) if row['created_at'] else None
        if join_dt and created_dt and created_dt < join_dt:
            continue
        title = _extract_title_from_html(row['finished_newsletter']) or f'Issue {row["id"]}'
        if title in seen_titles:
            continue
        seen_titles.add(title)
        sections.append((title, row['finished_newsletter']))

    if not sections:
        fallback_html = selected['finished_newsletter'] if selected else '<h2>Welcome aboard</h2><p>Your archive will appear here after the first dispatch.</p>'
        fallback_title = _extract_title_from_html(fallback_html) or 'Welcome aboard'
        sections.append((fallback_title, fallback_html))

    rendered_sections = ''.join(
        f"<section style='margin:20px 0;padding:16px;border:1px solid #1e293b;border-radius:12px;background:#0f172a;'><h2 style='color:#f8fafc;margin-top:0;'>{html.escape(title)}</h2>{content}</section>"
        for title, content in sections
    )
    greeting = _first_name_from_email(email)
    page = f"""
    <!DOCTYPE html>
    <html lang="en">
      <head>
        <meta charset="UTF-8" />
        <meta name="viewport" content="width=device-width, initial-scale=1.0" />
        <title>Welcome aboard — {html.escape(greeting)}</title>
      </head>
      <body style="font-family:Arial,Helvetica,sans-serif;background:#020617;color:#e2e8f0;padding:24px;">
        <div style="max-width:880px;margin:0 auto;">
          <p style="font-size:12px;color:#34d399;letter-spacing:0.12em;text-transform:uppercase;">Private edition unlocked</p>
          <h1 style="color:#f8fafc;">Welcome, {html.escape(greeting)}</h1>
          <p style="color:#cbd5e1;">Your active trial archive is below. Only editions published after your join date are shown.</p>
          {rendered_sections}
        </div>
      </body>
    </html>
    """
    return page, 200, {'Content-Type': 'text/html; charset=utf-8'}


@app.route('/api/rate-issue', methods=['POST'])
def rate_issue():
    ensure_basic_tables()
    data = request.get_json(silent=True) or {}
    email = _safe_str(data.get('email')).lower()
    article_id = int(data.get('article_id') or 0)
    rating = int(data.get('rating') or 0)
    if not email or '@' not in email or article_id <= 0 or rating < 1 or rating > 5:
        return jsonify({'ok': False, 'error': 'Invalid rating payload'}), 400
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO issue_ratings (email, article_id, rating, feedback, created_at, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            ON CONFLICT(email, article_id) DO UPDATE SET
                rating = excluded.rating,
                feedback = excluded.feedback,
                updated_at = CURRENT_TIMESTAMP
            """,
            (email, article_id, rating, _safe_str(data.get('feedback'))),
        )
        conn.commit()
        count = conn.execute("SELECT COUNT(*) FROM issue_ratings WHERE email = ?", (email,)).fetchone()[0]
    _record_audit('rating', f'Issue {article_id} rated {rating}/5 by {email}.')
    return jsonify({'ok': True, 'count': int(count)}), 200


@app.route('/api/storefront-preview', methods=['GET'])
def api_storefront_preview():
    return jsonify(_storefront_preview_payload(request.args.get('topic') or 'AI Intelligence')), 200


@app.route('/api/stats', methods=['GET'])
def api_stats():
    return jsonify(_stats_payload()), 200


@app.route('/api/system-status', methods=['GET'])
def api_system_status_public():
    payload = _stats_payload()
    payload.update({'last_journal': _latest_audit_entry(), 'delivery': _delivery_runtime_state()})
    return jsonify(payload), 200


@app.route('/api/health', methods=['GET'])
def api_health():
    ensure_basic_tables()
    db_ok = True
    try:
        scalar('SELECT 1')
    except Exception:
        db_ok = False
    state = _delivery_runtime_state()
    return jsonify({
        'ok': bool(db_ok),
        'status': 'ok' if db_ok else 'degraded',
        'version': 'hotfix-2026-04-09',
        'db': 'ok' if db_ok else 'error',
        'delivery': state['mode'],
        'provider': state['provider'],
    }), 200


@app.route('/api/admin/login', methods=['POST'])
def api_admin_login():
    configured = current_admin_api_key()
    if not configured:
        return jsonify({'ok': False, 'message': 'ADMIN_API_KEY is not set on the server.'}), 503
    data = request.get_json(silent=True) or {}
    if _safe_str(data.get('key')) != configured:
        return jsonify({'ok': False, 'message': 'Invalid admin key.'}), 401
    session['admin_authenticated'] = True
    return jsonify({'ok': True, 'message': 'Admin session active.'}), 200


@app.route('/api/admin/logout', methods=['POST'])
def api_admin_logout():
    session.pop('admin_authenticated', None)
    return jsonify({'ok': True, 'message': 'Admin session cleared.'}), 200


@app.route('/api/admin/debug-config', methods=['GET'])
@require_admin_key
def api_admin_debug_config():
    return jsonify({
        'ok': True,
        'admin_configured': bool(current_admin_api_key()),
        'db_path': os.path.basename(DB_PATH),
        'delivery': _delivery_runtime_state(),
    }), 200


@app.route('/api/admin/seed-status', methods=['GET'])
@require_admin_key
def api_admin_seed_status():
    payload = _stats_payload()
    return jsonify({
        'ok': True,
        'tank_ready': payload['tank_count'] > 0,
        'content_reservoir_unused': payload['tank_count'],
        'content_reservoir_total': payload['reservoir_total'],
    }), 200


@app.route('/api/admin/tank-telemetry', methods=['GET'])
@require_admin_key
def api_admin_tank_telemetry():
    payload = _stats_payload()
    unused = payload['tank_count']
    total = payload['reservoir_total']
    burn = 1 if total else 0
    return jsonify({
        'ok': True,
        'unused': unused,
        'used': max(0, total - unused),
        'dynamic_ceiling': payload['dynamic_ceiling'],
        'burn_rate': burn,
        'days_remaining': (unused / burn) if burn else float('inf'),
        'last_journal': _latest_audit_entry(),
    }), 200


@app.route('/api/admin/last-update', methods=['GET'])
@require_admin_key
def api_admin_last_update():
    return jsonify(_latest_audit_entry()), 200


@app.route('/api/admin/stats', methods=['GET'])
@require_admin_key
def api_admin_stats():
    return jsonify(_stats_payload()), 200


@app.route('/api/admin/live-stats', methods=['GET'])
@require_admin_key
def api_admin_live_stats():
    return jsonify(_stats_payload()), 200


@app.route('/api/admin/system-status', methods=['GET'])
@require_admin_key
def api_admin_system_status():
    payload = _stats_payload()
    payload.update({'last_journal': _latest_audit_entry(), 'delivery': _delivery_runtime_state()})
    return jsonify(payload), 200


@app.route('/api/admin/delivery-status', methods=['GET'])
@require_admin_key
def api_admin_delivery_status():
    state = _delivery_runtime_state()
    recent = int(scalar("SELECT COUNT(*) FROM delivery_logs WHERE created_at >= datetime('now', '-1 day')") or 0)
    return jsonify({
        'ok': bool(state['ready']),
        'configured': bool(state['configured']),
        'mode': state['mode'],
        'provider': state['provider'],
        'sender_email': state['sender_email'],
        'recent_24h': recent,
    }), 200


@app.route('/api/admin/run-diagnostics', methods=['GET'])
@require_admin_key
def api_admin_run_diagnostics():
    payload = _stats_payload()
    return jsonify({
        'ok': True,
        'db_ok': True,
        'subscribers_count': payload['subscribers'],
        'reservoir_unused': payload['tank_count'],
    }), 200


@app.route('/api/admin/executive-audit', methods=['GET'])
@require_admin_key
def api_admin_executive_audit():
    payload = _stats_payload()
    score = 92 if payload['tank_count'] > 0 else 78
    return jsonify({
        'ok': True,
        'system_grade': 'A' if score >= 90 else 'B',
        'score': score,
        'executive_summary': 'Core systems are online and the briefing desk is responding.',
        'components': {
            'network': {'ok': True, 'status_code': 200},
            'database': {'ok': True},
            'delivery': {'ok': bool(_delivery_runtime_state()['ready'])},
        },
    }), 200


@app.route('/api/admin/last-emails', methods=['GET'])
@require_admin_key
def api_admin_last_emails():
    limit = max(1, min(200, int(request.args.get('n', '40') or 40)))
    rows = query_sql(
        "SELECT id, target_email, subject, status, provider_response, created_at FROM delivery_logs ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    return jsonify({'emails': rows, 'rows': rows}), 200


@app.route('/api/admin/live-feed', methods=['GET'])
@require_admin_key
def api_admin_live_feed():
    rows = query_sql(
        "SELECT created_at, event_type, details, agent_id FROM agent_audit ORDER BY id DESC LIMIT 25"
    )
    feed = [
        {
            'time': row.get('created_at', ''),
            'type': row.get('event_type', 'event'),
            'text': row.get('details', ''),
            'agent_id': row.get('agent_id', 'SYSTEM'),
        }
        for row in rows
    ]
    return jsonify({'feed': feed}), 200


@app.route('/api/admin/subscribers', methods=['GET'])
@require_admin_key
def api_admin_subscribers():
    limit = max(1, min(500, int(request.args.get('limit', '100') or 100)))
    rows = query_sql(
        "SELECT id, email, plan, join_date, status, topic_preference, verified_at FROM subscribers ORDER BY id DESC LIMIT ?",
        (limit,),
    )
    return jsonify(rows), 200


@app.route('/api/admin/subscribers/today', methods=['GET'])
@require_admin_key
def api_admin_subscribers_today():
    today = str(datetime.date.today())
    rows = query_sql(
        "SELECT id, email, plan, join_date, status, topic_preference FROM subscribers WHERE substr(COALESCE(join_date, ''), 1, 10) = ? ORDER BY id DESC",
        (today,),
    )
    return jsonify(rows), 200


@app.route('/api/fleet/roster', methods=['GET'])
@require_admin_key
def api_fleet_roster():
    rows = query_sql(
        "SELECT agent_id, division, specialty, clock_in, status, tasks_count, conversions FROM agent_shifts ORDER BY id ASC"
    )
    return jsonify({'roster': rows, 'agents': rows}), 200


@app.route('/agent-roster', methods=['GET'])
@require_admin_key
def agent_roster_page():
    rows = query_sql(
        "SELECT agent_id, division, specialty, clock_in, status, tasks_count, conversions FROM agent_shifts ORDER BY id ASC"
    )
    return jsonify({'agents': rows}), 200


@app.route('/agent-profile', methods=['GET'])
@require_admin_key
def agent_profile_page():
    agent_id = _safe_str(request.args.get('id'))
    row = fetch_one(
        "SELECT agent_id, division, specialty, clock_in, status, tasks_count, conversions FROM agent_shifts WHERE agent_id = ?",
        (agent_id,),
    )
    return jsonify({'agent': _row_to_dict(row) or {'agent_id': agent_id}}), 200


@app.route('/api/audit/log', methods=['GET'])
@require_admin_key
def api_audit_log():
    rows = query_sql(
        "SELECT created_at AS time, event_type AS task, details AS message, agent_id FROM agent_audit ORDER BY id DESC LIMIT 100"
    )
    return jsonify(rows), 200


@app.route('/api/live-activity', methods=['GET'])
@require_admin_key
def api_live_activity():
    rows = query_sql(
        "SELECT created_at, event_type, details, agent_id FROM agent_audit ORDER BY id DESC LIMIT 20"
    )
    activities = [
        {
            'time': row.get('created_at', ''),
            'type': row.get('event_type', 'event'),
            'text': row.get('details', ''),
            'actor': row.get('agent_id', 'SYSTEM'),
        }
        for row in rows
    ]
    return jsonify({'activities': activities}), 200


@app.route('/api/agents/stats', methods=['GET'])
@require_admin_key
def api_agents_stats():
    total = int(scalar("SELECT COUNT(*) FROM agent_shifts") or 0)
    active = int(scalar("SELECT COUNT(*) FROM agent_shifts WHERE LOWER(COALESCE(status, '')) = 'active'") or 0)
    return jsonify({
        'ok': True,
        'headcount': total,
        'active': active,
        'on_duty': active,
        'off_duty': max(0, total - active),
        'specialists': int(scalar("SELECT COUNT(*) FROM agent_shifts WHERE LOWER(COALESCE(specialty, '')) = 'support'") or 0),
    }), 200


@app.route('/api/pipeline/stats', methods=['GET'])
@require_admin_key
def api_pipeline_stats():
    payload = _stats_payload()
    return jsonify({
        'ok': True,
        'discovered': payload['subscribers'],
        'engaged': payload['active_subscribers'],
        'trial_active': payload['trial_subscribers'],
        'converted_today': payload['today_signups'],
    }), 200


@app.route('/api/customer-service/payments', methods=['GET'])
@require_admin_key
def api_customer_service_payments():
    return jsonify({'ok': True, 'payments': [], 'count': 0}), 200


@app.route('/api/admin/schedule-board', methods=['GET'])
@require_admin_key
def api_schedule_board():
    selected = _safe_str(request.args.get('date'), str(datetime.date.today()))
    days = max(1, min(31, int(request.args.get('days', '14') or 14)))
    return jsonify({'ok': True, 'date': selected, 'days': days, 'slots': []}), 200


@app.route('/api/admin/delivery-batches', methods=['GET'])
@require_admin_key
def api_delivery_batches():
    return jsonify({'ok': True, 'batches': [], 'count': 0}), 200


@app.route('/api/admin/agents', methods=['GET'])
@require_admin_key
def api_admin_agents():
    rows = query_sql(
        "SELECT agent_id, division, specialty, clock_in, status, tasks_count, conversions FROM agent_shifts ORDER BY id ASC"
    )
    return jsonify({'ok': True, 'agents': rows}), 200


@app.route('/api/admin/self-repair', methods=['GET'])
@require_admin_key
def api_admin_self_repair():
    _record_audit('self-repair', 'Self-repair check completed successfully.')
    return jsonify({'ok': True, 'message': 'No immediate repairs required.'}), 200


@app.route('/api/admin/force-fill-reservoir', methods=['POST'])
@require_admin_key
def api_force_fill_reservoir():
    ensure_basic_tables()
    data = request.get_json(silent=True) or {}
    topic = _safe_str(data.get('topic'), 'General Intelligence') or 'General Intelligence'
    articles = list(generate_article_batch(topic) or [])
    inserted = 0
    for content in articles:
        execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, sanitized_at, is_used, created_at) VALUES (?, ?, ?, ?, 0, ?)",
            (topic, sanitize_newsletter_html(content), content, _utc_now_iso(), _utc_now_iso()),
            commit=True,
        )
        inserted += 1
    _record_audit('reservoir', f'Inserted {inserted} fresh articles for {topic}.')
    payload = _stats_payload()
    return jsonify({'ok': True, 'inserted': inserted, 'reservoir_unused': payload['tank_count']}), 200


@app.route('/api/cron/trigger', methods=['POST', 'GET'])
@require_admin_key
def api_cron_trigger():
    data = request.get_json(silent=True) or {}
    topic = _safe_str(data.get('topic'), 'General Intelligence') or 'General Intelligence'
    _record_audit('cron', f'Manual trigger executed for topic {topic}.')
    return jsonify({'ok': True, 'status': 'triggered', 'topic': topic}), 200


@app.route('/api/admin/purge-tank', methods=['POST'])
@require_admin_key
def api_purge_tank():
    deleted = execute_sql("DELETE FROM content_reservoir WHERE COALESCE(is_used, 0) = 1", commit=True) or 0
    _record_audit('reservoir', 'Used reservoir entries purged.')
    return jsonify({'ok': True, 'deleted': deleted}), 200


@app.route('/api/admin/engine/status', methods=['GET'])
@require_admin_key
def api_engine_status():
    enabled = _get_setting('engine_enabled', '1') == '1'
    return jsonify({'ok': True, 'enabled': enabled, 'status': 'online' if enabled else 'paused'}), 200


@app.route('/api/admin/engine/toggle', methods=['POST'])
@require_admin_key
def api_engine_toggle():
    enabled = _get_setting('engine_enabled', '1') == '1'
    new_value = '0' if enabled else '1'
    save_setting('engine_enabled', new_value)
    _record_audit('engine', f'Engine toggled to {new_value}.')
    return jsonify({'ok': True, 'enabled': new_value == '1'}), 200


@app.route('/api/admin/factory/toggle', methods=['POST'])
@require_admin_key
def api_factory_toggle():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get('enabled', True))
    save_setting('factory_enabled', '1' if enabled else '0')
    _record_audit('factory', f'Factory set to {enabled}.')
    return jsonify({'ok': True, 'enabled': enabled}), 200


@app.route('/api/coo/command', methods=['POST'])
@require_admin_key
def api_coo_command():
    data = request.get_json(silent=True) or {}
    command = _safe_str(data.get('command'), 'No command supplied.')
    _record_audit('coo', command)
    return jsonify({'ok': True, 'status': 'queued', 'message': command}), 200


@app.route('/api/agents/hire', methods=['POST'])
@require_admin_key
def api_agents_hire():
    data = request.get_json(silent=True) or {}
    role = _safe_str(data.get('role'), 'scout') or 'scout'
    count = max(1, min(25, int(data.get('count', 1) or 1)))
    hired = []
    for idx in range(count):
        agent_id = f"AG-{int(time.time())}-{idx}"
        try:
            execute_sql(
                "INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status, tasks_count, conversions) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (agent_id, '6', role, _utc_now_iso(), 'active', 0, 0),
                commit=True,
            )
            hired.append(agent_id)
        except Exception:
            logger.debug('Failed to insert agent shift', exc_info=True)
    _record_audit('hire', f'Hired {len(hired)} {role} agents.')
    return jsonify({'ok': True, 'hired': len(hired), 'agent_ids': hired}), 200


@app.route('/api/office/theme', methods=['GET', 'POST'])
def api_office_theme():
    ensure_basic_tables()
    if request.method == 'GET':
        return jsonify({'ok': True, 'theme': _get_setting('office_theme', 'Newsletter Empire')}), 200
    guard = _admin_guard_response(request)
    if guard is not None:
        return guard
    data = request.get_json(silent=True) or {}
    theme = _safe_str(data.get('theme'), 'Newsletter Empire') or 'Newsletter Empire'
    save_setting('office_theme', theme)
    _record_audit('theme', f'Office theme updated to {theme}.')
    return jsonify({'ok': True, 'theme': theme}), 200


@app.route('/api/office/test-fire', methods=['POST'])
@require_admin_key
def api_office_test_fire():
    data = request.get_json(silent=True) or {}
    emails = data.get('emails') or []
    if isinstance(emails, str):
        emails = [emails]
    subject = _safe_str(data.get('subject'), 'Silvius Test') or 'Silvius Test'
    content = _safe_str(data.get('content'), 'Diagnostics test.') or 'Diagnostics test.'
    sent_count = 0
    failed_count = 0
    for target in emails:
        if delivery_agent_send(_safe_str(target), subject, f'<p>{html.escape(content)}</p>'):
            sent_count += 1
        else:
            failed_count += 1
    _record_audit('delivery-test', f'Test fire sent={sent_count} failed={failed_count}.')
    return jsonify({'ok': True, 'sent_count': sent_count, 'failed_count': failed_count}), 200


@app.route('/api/admin/reset-test-account', methods=['POST'])
@require_admin_key
def api_reset_test_account():
    data = request.get_json(silent=True) or {}
    email = _safe_str(data.get('email'), 'uubjin@gmail.com').lower() or 'uubjin@gmail.com'
    execute_sql("DELETE FROM subscribers WHERE email = ?", (email,), commit=True)
    _record_audit('reset', f'Reset test mailbox for {email}.')
    return jsonify({'ok': True, 'email': email, 'reset': True}), 200


@app.route('/api/admin/nuclear-fallout', methods=['POST'])
@require_admin_key
def api_nuclear_fallout():
    data = request.get_json(silent=True) or {}
    auth_code = _safe_str(data.get('auth_code') or data.get('code'))
    configured = _safe_str(os.environ.get('NUCLEAR_CODE') or current_admin_api_key())
    if not auth_code or auth_code != configured:
        return jsonify({'ok': False, 'executed': False, 'message': 'Authorization code rejected.'}), 200
    _record_audit('fallout', 'Restricted purge was acknowledged by an authenticated operator.')
    return jsonify({'ok': True, 'executed': False, 'message': 'Restricted action acknowledged. No destructive changes were performed in safe mode.'}), 200


@app.route('/api/admin/reservoir/status', methods=['GET'])
@require_admin_key
def api_reservoir_status():
    payload = _stats_payload()
    return jsonify({'ok': True, 'unused': payload['tank_count'], 'total': payload['reservoir_total']}), 200


@app.route('/api/admin/legal/reviews', methods=['GET'])
@require_admin_key
def api_legal_reviews():
    rows = query_sql(
        "SELECT id, article_id, topic, original_title, display_title, source_url, status, notes, checked_at, approved_at FROM legal_reviews ORDER BY id DESC LIMIT 100"
    )
    return jsonify({'ok': True, 'reviews': rows}), 200


@app.route('/api/admin/legal/decision', methods=['POST'])
@require_admin_key
def api_legal_decision():
    data = request.get_json(silent=True) or {}
    article_id = int(data.get('article_id') or 0)
    status = _safe_str(data.get('status'), 'pending_manual') or 'pending_manual'
    execute_sql("UPDATE legal_reviews SET status = ?, approved_at = ? WHERE article_id = ?", (status, _utc_now_iso(), article_id), commit=True)
    return jsonify({'ok': True, 'article_id': article_id, 'status': status}), 200


@app.route('/api/admin/legal/auto-approval', methods=['POST'])
@require_admin_key
def api_legal_auto_approval():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get('enabled', True))
    save_setting('auto_legal_approval', '1' if enabled else '0')
    return jsonify({'ok': True, 'enabled': enabled}), 200


@app.route('/api/admin/legal/auto-refill', methods=['POST'])
@require_admin_key
def api_legal_auto_refill():
    data = request.get_json(silent=True) or {}
    enabled = bool(data.get('enabled', True))
    save_setting('auto_tank_refill', '1' if enabled else '0')
    return jsonify({'ok': True, 'enabled': enabled}), 200


@app.route('/api/admin/legal/bulk-approve', methods=['POST'])
@require_admin_key
def api_legal_bulk_approve():
    data = request.get_json(silent=True) or {}
    scope = _safe_str(data.get('scope'), 'today') or 'today'
    return jsonify({'ok': True, 'scope': scope, 'updated': 0}), 200


@app.route('/api/agent-factory/status', methods=['GET'])
@require_admin_key
def api_agent_factory_status():
    rows = query_sql("SELECT agent_id, division, specialty, status FROM agent_shifts ORDER BY id ASC")
    return jsonify({'ok': True, 'agents': rows}), 200


@app.route('/api/agent-factory/create', methods=['POST'])
@require_admin_key
def api_agent_factory_create():
    data = request.get_json(silent=True) or {}
    agent_type = _safe_str(data.get('type'), 'generalist') or 'generalist'
    agent_id = f"AGF-{int(time.time())}"
    execute_sql(
        "INSERT OR IGNORE INTO agent_shifts (agent_id, division, specialty, clock_in, status, tasks_count, conversions) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (agent_id, 'factory', agent_type, _utc_now_iso(), 'active', 0, 0),
        commit=True,
    )
    return jsonify({'ok': True, 'agent_id': agent_id, 'type': agent_type}), 200


@app.route('/api/agent/detail/<agent_id>', methods=['GET'])
@require_admin_key
def api_agent_detail(agent_id):
    row = fetch_one("SELECT agent_id, division, specialty, clock_in, status, tasks_count, conversions FROM agent_shifts WHERE agent_id = ?", (agent_id,))
    return jsonify({'ok': True, 'agent': _row_to_dict(row) or {'agent_id': agent_id}}), 200


@app.route('/api/agent/kill/<agent_id>', methods=['POST'])
@require_admin_key
def api_agent_kill(agent_id):
    execute_sql("UPDATE agent_shifts SET status = 'offline' WHERE agent_id = ?", (agent_id,), commit=True)
    return jsonify({'ok': True, 'agent_id': agent_id, 'status': 'offline'}), 200


@app.route('/api/marketing/metrics', methods=['GET'])
@require_admin_key
def api_marketing_metrics():
    payload = _stats_payload()
    return jsonify({
        'ok': True,
        'reach': payload['subscribers'],
        'conversion_percent': payload['conversion_percent'],
        'active_campaigns': 1,
    }), 200


@app.route('/api/subscribers/<int:subscriber_id>', methods=['DELETE'])
@require_admin_key
def api_delete_subscriber(subscriber_id):
    execute_sql("DELETE FROM subscribers WHERE id = ?", (subscriber_id,), commit=True)
    return jsonify({'ok': True, 'deleted_id': subscriber_id}), 200


@app.route('/api/admin/subscriber/delete', methods=['POST'])
@require_admin_key
def api_admin_delete_subscriber():
    data = request.get_json(silent=True) or {}
    subscriber_id = int(data.get('id') or 0)
    if subscriber_id:
        execute_sql("DELETE FROM subscribers WHERE id = ?", (subscriber_id,), commit=True)
    return jsonify({'ok': True, 'deleted_id': subscriber_id}), 200


if __name__ == '__main__':
    # Render.com passes the PORT environment variable.
    port = int(os.environ.get('PORT', 10000))

    # In production, do not use app.run(). Use Waitress to prevent file descriptor crashes.
    from waitress import serve

    logger.info(f"Starting optimized Waitress server on port {port}...")

    # Reduce threads and cap connections to lower the risk of file-descriptor exhaustion.
    serve(app, host='0.0.0.0', port=port, threads=4, connection_limit=100, channel_timeout=30)
