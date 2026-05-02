import os
import sqlite3
import threading
import time
import json
import base64
import logging
import re
import html
import datetime
import functools
import requests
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
# --- Optional third-party feature flags (fail-safe imports) ---
HAS_RESEND = False
HAS_CELERY = False
HAS_REDIS = False

try:
    import resend as _resend_pkg  # optional Resend SDK
    HAS_RESEND = True
except Exception:
    _resend_pkg = None

try:
    from celery import Celery  # optional Celery
    HAS_CELERY = True
except Exception:
    Celery = None

try:
    import redis as _redis_pkg  # optional Redis client
    HAS_REDIS = True
except Exception:
    _redis_pkg = None


# --- App & Logging -------------------------------------------------
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(BASE_DIR, 'empire_customers.db')

app = Flask(__name__, static_folder='')
# Wide-open CORS for admin / API interactions per recovery directive
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)
app.secret_key = os.environ.get('FLASK_SECRET_KEY') or os.environ.get('ADMIN_COOKIE_SECRET') or 'dev-silvius-secret'

CURRENT_ENGINE_VERSION = os.environ.get('CURRENT_ENGINE_VERSION') or "XNS_v1.0.3e | Render Sync Patch"


# --- DB helpers ----------------------------------------------------
def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def execute_sql(query, params=(), commit=False, fetch_lastrowid=False):
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute(query, params)
        if commit:
            conn.commit()
            if fetch_lastrowid:
                return cur.lastrowid
            return True
        rows = cur.fetchall()
        return rows
    finally:
        try:
            cur.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def query_sql(query, params=(), one=False):
    rows = execute_sql(query, params)
    if one:
        return dict(rows[0]) if rows else None
    return [dict(r) for r in rows]


def fetch_one(query, params=()):
    return query_sql(query, params, one=True)


def scalar(query, params=()):
    row = fetch_one(query, params)
    if row:
        return list(row.values())[0]
    return None


def ensure_basic_tables():
    # Create conservative, compatible schemas used by admin UI and delivery helpers
    try:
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
                verified_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''', commit=True)

        execute_sql('''
            CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                target_email TEXT,
                subject TEXT,
                topic TEXT,
                source TEXT,
                referrer TEXT,
                status TEXT,
                provider_response TEXT,
                timestamp INTEGER,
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

        # Optional tables used by some admin flows; non-fatal if left empty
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
                auto_approved INTEGER DEFAULT 0,
                notes TEXT,
                checked_at TEXT,
                approved_at TEXT
            )
        ''', commit=True)

    except Exception as e:
        logger.error('Failed to ensure basic tables: %s', e)


def verify_global_schema():
    """Ensure a comprehensive set of tables exist for the full application.
    This function is idempotent and safe to run at import/startup.
    """
    master_tables = {
        'app_settings': '''
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TEXT
            )
        ''',
        'subscribers': '''
            CREATE TABLE IF NOT EXISTS subscribers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE,
                plan TEXT,
                join_date TEXT,
                last_engaged TEXT,
                status TEXT,
                topic_preference TEXT,
                verified_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''',
        'delivery_logs': '''
            CREATE TABLE IF NOT EXISTS delivery_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                target_email TEXT,
                subject TEXT,
                topic TEXT,
                source TEXT,
                referrer TEXT,
                status TEXT,
                provider_response TEXT,
                timestamp INTEGER,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''',
        'delivery_log': '''
            CREATE TABLE IF NOT EXISTS delivery_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT,
                provider_response TEXT,
                status TEXT,
                article_id INTEGER,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        ''',
        'content_reservoir': '''
            CREATE TABLE IF NOT EXISTS content_reservoir (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                niche_topic TEXT,
                finished_newsletter TEXT,
                raw_source_data TEXT,
                is_used INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''',
        'legal_reviews': '''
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
                auto_approved INTEGER DEFAULT 0,
                notes TEXT,
                checked_at TEXT,
                approved_at TEXT
            )
        ''',
        'agent_audit': '''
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
        ''',
        'agent_shifts': '''
            CREATE TABLE IF NOT EXISTS agent_shifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT,
                division TEXT,
                specialty TEXT,
                clock_in TEXT,
                clock_out TEXT,
                tasks_count INTEGER DEFAULT 0,
                conversions INTEGER DEFAULT 0,
                performance_score REAL DEFAULT 0,
                status TEXT DEFAULT 'active'
            )
        ''',
        'system_logs': '''
            CREATE TABLE IF NOT EXISTS system_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT,
                message TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        ''',
    }

    for name, ddl in master_tables.items():
        try:
            execute_sql(ddl, commit=True)
        except Exception as e:
            logger.warning('verify_global_schema failed for %s: %s', name, e)


# Run the schema verifier at import/startup to heal missing tables
try:
    verify_global_schema()
except Exception as _e:
    logger.warning('verify_global_schema initial run failed: %s', _e)


# --- Admin helpers / auth -----------------------------------------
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


# --- Resend client initialization (safe) --------------------------
resend_client = None
if HAS_RESEND and _resend_pkg is not None:
    try:
        _api_key = os.environ.get('RESEND_API_KEY', '')
        if _api_key and hasattr(_resend_pkg, 'Resend'):
            try:
                resend_client = _resend_pkg.Resend(_api_key)
                logger.info('Resend client initialized')
            except Exception as _e:
                logger.warning('Resend client failed to initialize: %s', _e)
        else:
            logger.info('Resend SDK present but no RESEND_API_KEY provided')
    except Exception as _e:
        logger.warning('Resend init failed: %s', _e)
else:
    resend_client = None


# --- Scraper agent feature flags & imports (fail-safe) ----------
HAS_FEEDPARSER = False
HAS_NEWSPAPER = False
HAS_BS4 = False

try:
    import feedparser as _feedparser
    HAS_FEEDPARSER = True
except Exception:
    _feedparser = None

try:
    import newspaper as _newspaper_pkg
    HAS_NEWSPAPER = True
except Exception:
    _newspaper_pkg = None

try:
    from bs4 import BeautifulSoup as _BeautifulSoup
    HAS_BS4 = True
except Exception:
    _BeautifulSoup = None

# Optional Google Generative AI (Gemini) SDK — keep optional to allow offline runs
HAS_GENAI = False
try:
    import google.generativeai as genai
    HAS_GENAI = True
except Exception:
    genai = None

import re
import html as _html
from urllib.parse import urlparse, quote_plus


def the_gold_sieve(raw_paragraphs):
    """Extract a short, factual sentence from a list of paragraphs."""
    if not raw_paragraphs:
        return ""

    full_text = " ".join([str(p or '').strip() for p in raw_paragraphs if str(p or '').strip()])
    sentences = [s.strip().rstrip('.!?') + '.' for s in re.split(r'(?<=[.!?]) +', full_text) if len(s.strip()) > 20]
    if not sentences:
        return ""

    best_sentence = ""
    highest_score = -999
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

    return best_sentence or sentences[0]


def sanitize_article_html(article_text, top_image=None):
    """Sanitize article HTML/text for inclusion in newsletters.

    Uses BeautifulSoup if available, otherwise falls back to simple paragraph escaping.
    """
    try:
        bs = _BeautifulSoup if '_BeautifulSoup' in globals() and _BeautifulSoup is not None else None
    except Exception:
        bs = None

    if bs:
        try:
            soup = bs(article_text or '', 'html.parser')
        except Exception:
            return _html.escape(str(article_text or ''))

        for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside', 'form', 'iframe']):
            node.decompose()

        for img in soup.find_all('img'):
            img.attrs.pop('width', None)
            img.attrs.pop('height', None)
            base_style = img.get('style', '')
            add_style = 'max-width:100%; border-radius:8px; margin-bottom:20px; display:block;'
            img['style'] = (base_style + ';' + add_style).strip(';')
            if not img.get('src'):
                img.decompose()

        for a in soup.find_all('a'):
            href = a.get('href')
            a['style'] = 'color:#ffffff; text-decoration:none;'
            if href:
                a['target'] = '_blank'
                a['rel'] = 'noopener noreferrer'
            else:
                a.replace_with(a.get_text())

        if top_image and not soup.find('img'):
            img_tag = soup.new_tag('img', src=str(top_image))
            img_tag['style'] = 'max-width:100%; border-radius:8px; margin-bottom:20px; display:block;'
            soup.insert(0, img_tag)

        for p in soup.find_all('p'):
            existing = p.get('style', '')
            p['style'] = (existing + '; color:#cbd5e1; line-height:1.6; margin-bottom:16px; font-family: sans-serif;').strip(';')

        return str(soup)

    # Fallback: escape and wrap paragraphs
    parts = [p.strip() for p in str(article_text or '').split('\n') if p.strip()]
    html_parts = []
    if top_image:
        html_parts.append(f'<img src="{_html.escape(str(top_image))}" style="max-width:100%; border-radius:8px; margin-bottom:20px; display:block;" />')
    for p in parts:
        html_parts.append(f'<p style="color:#cbd5e1; line-height:1.6; margin-bottom:16px; font-family: sans-serif;">{_html.escape(p)}</p>')
    return '\n'.join(html_parts)


def run_ai_task(arg1, arg2=None, top_image=None, max_output_tokens=800, model_hint=None):
    """Run the cognitive engine (Gemini) if available, with graceful fallback.

    Flexible signature to preserve existing call sites:
      run_ai_task(raw_text, prompt, top_image=...)
      run_ai_task(system_prompt, prompt)
      run_ai_task(prompt)

    When a long raw_text is passed as the first arg and a short prompt as the
    second, we treat arg1 as the raw_text and arg2 as the user prompt (this is
    the preferred form for content formatting). If the Gemini SDK and
    GEMINI_API_KEY are available, the function will call the API; otherwise it
    falls back to a conservative local formatter that preserves the top image
    and returns simple HTML.
    """
    try:
        system_prompt = None
        user_prompt = None
        raw_text = None

        if arg2 is None:
            user_prompt = arg1
        else:
            # Heuristic: if first argument is long text, treat it as raw_text
            if isinstance(arg1, str) and len(arg1) > 250 and isinstance(arg2, str):
                raw_text = arg1
                user_prompt = arg2
            else:
                # Treat arg1 as system prompt (may be used by callers like scripts)
                system_prompt = arg1
                user_prompt = arg2

        final_prompt = ''
        if system_prompt:
            final_prompt += str(system_prompt).strip() + '\n\n'
        if user_prompt:
            final_prompt += str(user_prompt).strip() + '\n\n'
        if raw_text:
            final_prompt += 'RAW_CONTENT_START\n' + str(raw_text).strip() + '\nRAW_CONTENT_END\n\n'

        if top_image:
            # Critical instruction: require the model to include the hero image and use strict HTML tags
            final_prompt = (
                f"Format the output as clean HTML using <h2> and <p> tags. "
                f"You MUST include the following hero image at the very top of the article: <img src='{top_image}'>.\n\n"
            ) + final_prompt

        # Attempt to call Gemini via google.generativeai if configured
        api_key = os.environ.get('GEMINI_API_KEY') or os.environ.get('GENAI_API_KEY') or os.environ.get('GOOGLE_API_KEY')
        if HAS_GENAI and api_key:
            try:
                # Configure the SDK (idempotent)
                try:
                    genai.configure(api_key=api_key)
                except Exception:
                    # Some genai versions expect client setup elsewhere; ignore failures
                    pass

                # Preferred method varies by SDK version; try common entrypoints
                if hasattr(genai, 'generate'):
                    resp = genai.generate(model=(model_hint or 'gemini-1.0'), prompt=final_prompt, max_output_tokens=max_output_tokens)
                    out = getattr(resp, 'text', None) or (resp.get('output') if isinstance(resp, dict) else None)
                elif hasattr(genai, 'text') and hasattr(genai.text, 'generate'):
                    resp = genai.text.generate(model=(model_hint or 'gemini-1.0'), input=final_prompt, max_output_tokens=max_output_tokens)
                    # Some SDKs return a nested structure
                    out = ''
                    if hasattr(resp, 'text'):
                        out = resp.text
                    elif isinstance(resp, dict):
                        out = resp.get('candidates', [{}])[0].get('content') or resp.get('output') or ''
                    else:
                        out = str(resp)
                else:
                    # Last-resort: try a simple call
                    resp = genai.generate_text if hasattr(genai, 'generate_text') else None
                    if resp:
                        r = resp(model=(model_hint or 'gemini-1.0'), prompt=final_prompt)
                        out = getattr(r, 'text', None) or str(r)
                    else:
                        out = None

                if out:
                    return str(out).strip()
            except Exception as e:
                logger.warning('run_ai_task: Gemeni call failed, falling back: %s', e)

        # Fallback: Conservative local formatter
        try:
            # If raw_text available, use sanitize_article_html to preserve images
            if raw_text:
                return sanitize_article_html(raw_text, top_image=top_image)
            # If only a prompt/system prompt, return the prompt wrapped as a paragraph
            return '<p>' + _html.escape(str(user_prompt or system_prompt or '')[:2000]) + '</p>'
        except Exception as e:
            logger.debug('run_ai_task fallback formatter failed: %s', e)
            return str(user_prompt or system_prompt or '')
    except Exception as e:
        logger.exception('run_ai_task unexpected error: %s', e)
        return str(arg2 or arg1 or '')
<<<<<<< HEAD

def generate_article_batch(topic="General"):
    logger_local = logging.getLogger('silvius')
    logger_local.info(f"Generating high-fidelity article batch for topic: {topic}")
    try:
        # Try to use newspaper3k when available, else fallback to BeautifulSoup parsing
        try:
            from newspaper import Article
        except Exception:
            Article = None

        encoded_topic = quote_plus(topic or '')
        feed_url = f"https://news.google.com/rss/search?q={encoded_topic}&hl=en-US&gl=US&ceid=US:en"
        parsed_feed = _feedparser.parse(feed_url) if _feedparser is not None else type('X', (), {'entries': []})()
        articles = []

        # Process the top lead story for the main briefing
        for entry in getattr(parsed_feed, 'entries', [])[:5]:
            try:
                hero_image = ''
                domain = urlparse(entry.get('link', '#')).netloc.replace('www.', '').upper() if entry.get('link') else 'MARKET SOURCE'

                raw_text = ''
                paragraphs = []
                if Article is not None and entry.get('link'):
                    try:
                        art = Article(entry.get('link'))
                        art.download()
                        art.parse()
                        raw_text = getattr(art, 'text', '') or ''
                        hero_image = getattr(art, 'top_image', '') or ''
                    except Exception:
                        raw_text = ''

                if not raw_text and _BeautifulSoup is not None and entry.get('link'):
                    try:
                        r = requests.get(entry.get('link'), timeout=8)
                        soup = _BeautifulSoup(r.content, 'html.parser')
                        for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside', 'form']):
                            node.extract()
                        paragraphs = [p.get_text(' ', strip=True) for p in soup.find_all('p') if len(p.get_text(' ', strip=True)) > 40]
                    except Exception:
                        paragraphs = []

                if not paragraphs and raw_text:
                    paragraphs = [p.strip() for p in raw_text.split('\n') if len(p.strip()) > 40]

                # Prepare curated variables via curator helpers
                article_text_for_sanitize = '\n'.join(paragraphs) if paragraphs else (raw_text or entry.get('summary', ''))
                try:
                    # Preferred path: ask the cognitive engine to format HTML and
                    # preserve the primary hero image. Provide a strict prompt so
                    # returned content is valid HTML with <h2>, <p>, and optional
                    # <img> at the top. If the engine is unavailable or returns
                    # non-HTML, fall back to local sanitizer.
                    ai_system_prompt = (
                        "You are an expert HTML formatter. Given raw article text, return a clean, rights-safe HTML fragment. "
                        "Use <h2> for the main headline and <p> for paragraphs. Do not include <script>, <style>, or external CSS links. "
                        "If a primary hero image URL is provided, include it as an <img> tag at the very top of the returned HTML and preserve the URL. "
                        "Use inline styles only for images (max-width:100%; border-radius:8px; margin-bottom:20px; display:block). Return only the HTML fragment."
                    )
                    ai_user_prompt = f"Format the output as clean HTML using <h2> and <p> tags. You MUST include the following hero image at the very top of the article: <img src='{hero_image}'>. Then format the following raw article text into well-structured HTML."
                    clean_html = None
                    try:
                        ai_out = run_ai_task(article_text_for_sanitize, ai_user_prompt, top_image=hero_image)
                        if isinstance(ai_out, str) and (('<p' in ai_out.lower()) or ('<h' in ai_out.lower()) or ('<img' in ai_out.lower())):
                            # Always sanitize AI-produced HTML before using it
                            try:
                                clean_html = sanitize_article_html(ai_out, top_image=hero_image)
                            except Exception:
                                # If sanitization fails for any reason, fall back to conservative sanitizer of raw text
                                clean_html = sanitize_article_html(article_text_for_sanitize, hero_image)
                        else:
                            # If the engine returned unexpected output, fall back
                            clean_html = sanitize_article_html(article_text_for_sanitize, hero_image)
                    except Exception as _e:
                        logger_local.debug('run_ai_task failed or unavailable: %s', _e)
                        clean_html = sanitize_article_html(article_text_for_sanitize, hero_image)
                except Exception as _e:
                    logger_local.debug('sanitize_article_html failed: %s', _e)
                    clean_html = _html.escape(str(article_text_for_sanitize))

                sieve_text = the_gold_sieve(paragraphs) if paragraphs else (entry.get('summary') or "Field operatives point to a rapid consolidation of resources.")
                trajectory = "<br><br>".join(paragraphs[2:6]) if len(paragraphs) > 2 else (paragraphs[0] if paragraphs else '')

                # Build premium HTML fragment using cleaned content
                title_text = (entry.get('title') or f'Radar Sweep: {topic}').strip()
                html_content = f"""
                <div style="font-family: 'Georgia', serif; max-width: 800px; margin: 0 auto; background-color: #0f172a; color: #f8fafc; padding: 40px; border-radius: 8px;">
                    <div style="display: flex; justify-content: space-between; border-bottom: 1px solid #1e293b; padding-bottom: 10px; margin-bottom: 30px; font-family: sans-serif; font-size: 10px; color: #94a3b8; text-transform: uppercase; letter-spacing: 1px;">
                        <span>ISSUE | {topic.upper()}</span>
                        <span>DATE: {datetime.datetime.now().strftime('%Y-%m-%d')}</span>
                    </div>
                    <h1 style="font-size: 24px; color: #f1f5f9; margin-bottom: 20px; line-height: 1.2;">{_html.escape(title_text)}</h1>
                    {f'<img src="{hero_image}" style="width:100%; border-radius:8px; margin-bottom:15px;" />' if hero_image else ''}
                    {clean_html}
                    <blockquote style="border-left: 3px solid #10b981; margin: 0 0 30px 0; padding: 15px 20px; background-color: #1e293b; font-style: italic; color: #94a3b8; line-height: 1.6; font-size: 15px;">"{_html.escape(str(sieve_text))}"</blockquote>
                </div>
                """
                articles.append({'title': title_text, 'html': html_content})
            except Exception as e:
                logger_local.debug('Failed to process feed entry: %s', e)
        return articles
    except Exception as e:
        logger_local.error('generate_article_batch failed: %s', e)
        return []


def seed_reservoir_if_empty(topic):
    logger.info(f"Checking reservoir for topic: {topic}")
    try:
        existing = fetch_one("SELECT COUNT(*) as count FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,))
        if existing and existing.get('count') and int(existing.get('count')) > 0:
            logger.info("Reservoir already has unused content. Skipping seed.")
            return True

        logger.info("Reservoir is empty for topic. Triggering generation...")
        articles = generate_article_batch(topic)

        if not articles:
            logger.warning("No articles generated. Reservoir remains empty.")
            return False

        full_newsletter_html = "<h1 style='text-align:center; color:#38bdf8;'>Your VIP Briefing</h1>"
        for art in articles:
            full_newsletter_html += art.get('html', '')

        try:
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, CURRENT_TIMESTAMP)",
                (topic, full_newsletter_html),
                commit=True,
            )
            logger.info("Successfully seeded reservoir with new VIP Briefing.")
            return True
        except Exception:
            logger.error("Failed to persist seeded reservoir item", exc_info=True)
            return False
    except Exception as e:
        logger.error(f"Failed to seed reservoir: {e}")
        return False


# --- Delivery helper ----------------------------------------------
def delivery_agent_send(target_email, subject, html_content):
    """Send email via Resend SDK if available, otherwise fall back to HTTP.
    Always record an entry in `delivery_logs`.
    """
    sender = os.environ.get('SENDER_EMAIL', 'onboarding@resend.dev')
    display = os.environ.get('SENDER_DISPLAY_NAME', 'Silvius Empire')
    api_key = os.environ.get('RESEND_API_KEY', '')

    # Create an initial audit row (best-effort)
    log_id = None
    try:
        log_id = execute_sql(
            """
            INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at)
            VALUES (?, ?, 'pending', ?, CURRENT_TIMESTAMP)
            """,
            (target_email, subject, 'queued'),
            commit=True,
            fetch_lastrowid=True,
        )
    except Exception as e:
        logger.debug('Failed to insert initial delivery log: %s', e)

    # Attempt Resend SDK first if available
    if resend_client:
        try:
            if hasattr(resend_client, 'emails') and hasattr(resend_client.emails, 'send'):
                # SDK call - best-effort
                resp = resend_client.emails.send({
                    'from': f"{display} <{sender}>",
                    'to': target_email,
                    'subject': subject,
                    'html': html_content,
                })
                provider_response = str(resp)
                try:
                    execute_sql(
                        "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                        ('sent', provider_response[:400], log_id),
                        commit=True,
                    )
                except Exception:
                    pass
                return True
        except Exception as e:
            logger.warning('Resend SDK send failed, falling back to HTTP: %s', e)

    # Fallback to HTTP POST to Resend API
    if api_key and api_key.lower() != 'change-me':
        try:
            payload = {
                'from': f"{display} <{sender}>",
                'to': target_email,
                'subject': subject,
                'html': html_content,
            }
            headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}
            r = requests.post('https://api.resend.com/emails', json=payload, headers=headers, timeout=15)
            status = 'sent' if r.ok else 'failed'
            prov = f"{r.status_code}:{(r.text or '')[:400]}"
            try:
                execute_sql(
                    "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                    (status, prov, log_id),
                    commit=True,
                )
            except Exception:
                pass
            return r.ok
        except Exception as e:
            logger.error('HTTP send to Resend failed: %s', e)
            try:
                execute_sql(
                    "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                    ('failed', str(e)[:400], log_id),
                    commit=True,
                )
            except Exception:
                pass
            return False

    # Simulation / no key
    try:
        sim_resp = f"SIMULATED - {datetime.datetime.utcnow().isoformat()}"
        execute_sql(
            "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
            ('simulated', sim_resp[:400], log_id),
            commit=True,
        )
    except Exception:
        pass
    logger.info('[SIMULATION] Would have sent email to %s', target_email)
    return True


# --- Trial activation (durable fallback) -------------------------
def _enqueue_trial_activation(payload):
    em = (payload.get('email') or '').strip()
    tp = (payload.get('topic') or 'general')
    src = payload.get('source', 'legacy')
    rf = payload.get('referrer', '')

    # Persist to delivery_logs for durable auditing
    try:
        execute_sql(
            "INSERT INTO delivery_logs (email, topic, source, referrer, timestamp, created_at) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (em, tp, src, rf, int(time.time())),
            commit=True,
        )
    except Exception as e:
        print(f"DB Error: {e}")

    # Attempt live send (best-effort) — fetch or seed content_reservoir and render
    try:
        content_html = None
        article_id = None
        try:
            row = fetch_one(
                "SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1",
                (tp,),
            )
            if row:
                article_id = row.get('id') if isinstance(row, dict) else (row[0] if len(row) > 0 else None)
                content_html = row.get('finished_newsletter') if isinstance(row, dict) else (row[1] if len(row) > 1 else None)
        except Exception as e:
            logger.debug('Reservoir read failed: %s', e)

        # If no unused article, attempt to seed (scrape) then re-query
        if not content_html:
            try:
                seeded = seed_reservoir_if_empty(tp)
                if seeded:
                    row = fetch_one(
                        "SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1",
                        (tp,),
                    )
                    if row:
                        article_id = row.get('id') if isinstance(row, dict) else (row[0] if len(row) > 0 else None)
                        content_html = row.get('finished_newsletter') if isinstance(row, dict) else (row[1] if len(row) > 1 else None)
            except Exception as e:
                logger.warning('Seeding reservoir failed: %s', e)

        # Mark as used and prepare HTML body
        if article_id and content_html:
            try:
                execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)
            except Exception:
                logger.debug('Failed to mark reservoir item as used')

        try:
            # Generate a URL-safe Base64 token for edition unlock links
            try:
                token = base64.urlsafe_b64encode(f"{em}|{article_id}".encode('utf-8')).decode('utf-8') if em and article_id else ''
            except Exception:
                token = ''
            with app.app_context():
                html_body = render_template('newsletter_premium.html', topic=tp, user_email=em, main_content=(content_html or "<p>Welcome to Silvius.</p>"), token=token)
        except Exception as e:
            logger.warning('Template render failed, falling back to simple HTML: %s', e)
            html_body = content_html or "<p>Welcome to Silvius.</p>"

        subject = f"Silvius Intel: {tp.capitalize()}"
        try:
            delivery_agent_send(em, subject, html_body)
        except Exception as e:
            logger.warning('delivery_agent_send failed: %s', e)
    except Exception as ex:
        logger.exception('_enqueue_trial_activation final send failed: %s', ex)


# --- Routes (subset pulled from the full backup to restore Admin UI) ---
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
    return render_template('admin.html', current_engine_version="v2.1")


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
    now = datetime.datetime.utcnow().isoformat() + 'Z'
    try:
        try:
            existing = fetch_one('SELECT id FROM subscribers WHERE email = ?', (email,))
            if existing:
                execute_sql('UPDATE subscribers SET plan = ?, last_engaged = ?, topic_preference = ? WHERE email = ?', (plan, now, preferred_topic, email), commit=True)
            else:
                execute_sql('INSERT INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference) VALUES (?, ?, ?, ?, ?, ?)', (email, plan, now, now, 'trial', preferred_topic), commit=True)
        except sqlite3.Error as db_err:
            logger.error('Database error during start_trial: %s', db_err)
            return jsonify({'ok': False, 'error': 'database_error', 'detail': str(db_err)}), 500

        # Durability: record delivery/log and enqueue background send
        payload = {'email': email, 'topic': preferred_topic, 'source': data.get('source', 'legacy'), 'referrer': data.get('referrer', '')}
        try:
            t = threading.Thread(target=_enqueue_trial_activation, args=(payload,))
            t.daemon = True
            t.start()
        except Exception:
            _enqueue_trial_activation(payload)

        return jsonify({'ok': True, 'email': email, 'plan': plan}), 200
    except Exception as e:
        logger.exception('start-trial failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500

    # archive list (last 5 used articles)
    archive_rows = query_sql('SELECT id, niche_topic, finished_newsletter, created_at FROM content_reservoir WHERE is_used=1 ORDER BY id DESC LIMIT 5')
    archive_list = []
    for r in archive_rows:
        iid = r.get('id')
        try:
            issue_token = base64.urlsafe_b64encode(f"{email}|{iid}".encode('utf-8')).decode('utf-8') if email else ''
        except Exception:
            issue_token = ''
        raw_html = r.get('finished_newsletter') or ''
        title_text = re.sub('<[^<]+?>', '', raw_html or '')
        title = (title_text.strip()[:80]) if title_text else f'Issue #{iid}'
        archive_list.append({'id': iid, 'token': issue_token, 'title': title, 'date': r.get('created_at')})

    try:
        current_token = base64.urlsafe_b64encode(f"{email}|{article_id}".encode('utf-8')).decode('utf-8') if email and article_id else ''
    except Exception:
        current_token = token or ''

    # Phase 3: render
    return render_template(
        'vip_portal.html',
        user_name=(email.split('@')[0].upper() if email else 'GUEST'),
        email=email,
        member_days=member_days,
        tonio_location="Clearwater Intelligence Hub",
        article_id=article_id,
        article_topic=topic,
        display_date=datetime.datetime.now().strftime('%Y-%m-%d'),
        current_date=datetime.datetime.now().isoformat(),
        article_content=finished_newsletter,
        archive=archive_list,
        token=current_token,
    )


@app.route('/api/stats', methods=['GET'])
def api_stats():
    try:
        subs = scalar('SELECT COUNT(1) FROM subscribers') or 0
    except Exception:
        subs = 0
    return jsonify({'status': 'online', 'subscribers': int(subs), 'revenue_estimate': 0}), 200


@app.route('/api/agent-factory/status', methods=['GET', 'OPTIONS'])
def api_agent_factory_status():
    try:
        return jsonify({'status': 'online', 'factory': 'idle', 'agents': []}), 200
    except Exception as e:
        logger.exception('agent-factory.status mock failed: %s', e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/admin/system-status')
@require_admin_key
def api_admin_system_status():
    try:
        return jsonify({'status': 'online', 'summary': {}, 'checks': []}), 200
    except Exception as e:
        logger.exception('api_admin_system_status failed: %s', e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/admin/force-fill-reservoir', methods=['POST', 'OPTIONS'])
@require_admin_key
def api_admin_force_fill_reservoir():
    try:
        payload = {}
        try:
            payload = request.get_json(silent=True) or request.form.to_dict() or {}
        except Exception:
            payload = {}
        topic = payload.get('topic') or payload.get('niche') or 'General'
        seeded = False
        try:
            seeded = seed_reservoir_if_empty(topic)
        except Exception as e:
            logger.exception('seed_reservoir_if_empty failed: %s', e)
            seeded = False
        return jsonify({'ok': bool(seeded), 'topic': topic}), 200
    except Exception as e:
        logger.exception('api_admin_force_fill_reservoir failed: %s', e)
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/cron/trigger', methods=['GET', 'POST', 'OPTIONS'])
def api_cron_trigger():
    try:
        return jsonify({'status': 'triggered', 'message': 'Manual ignition (mock)'}), 200
    except Exception as e:
        logger.exception('api_cron_trigger failed: %s', e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/<path:subpath>', methods=['GET', 'POST', 'OPTIONS'])
def api_catch_all(subpath):
    # Generic fallback to ensure frontend never receives a 404 for /api/*
    try:
        return jsonify({'status': 'online', 'endpoint': f'/api/{subpath}', 'message': 'Mock endpoint active', 'data': {}}), 200
    except Exception as e:
        logger.exception('api_catch_all failed for %s: %s', subpath, e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


# --- Global error handlers (safety net) ---------------------------
@app.errorhandler(404)
def handle_404(err):
    logger.debug('404 handled: %s', err)
    return jsonify({"status": "mock", "message": "Endpoint not yet implemented", "data": []}), 404


@app.errorhandler(500)
def handle_500(err):
    # err may be an Exception or HTTPException; log and return safe JSON
    try:
        logger.exception('Unhandled exception: %s', err)
    except Exception:
        logger.error('Unhandled exception (logging failed)')
    return jsonify({"success": False, "error": "Internal system recovered safely.", "details": str(err)}), 500


if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))

=======

def generate_article_batch(topic="General"):
    logger_local = logging.getLogger('silvius')
    logger_local.info(f"Generating high-fidelity article batch for topic: {topic}")
    try:
        # Try to use newspaper3k when available, else fallback to BeautifulSoup parsing
        try:
            from newspaper import Article
        except Exception:
            Article = None

        encoded_topic = quote_plus(topic or '')
        feed_url = f"https://news.google.com/rss/search?q={encoded_topic}&hl=en-US&gl=US&ceid=US:en"
        parsed_feed = _feedparser.parse(feed_url) if _feedparser is not None else type('X', (), {'entries': []})()
        articles = []

        # Process the top lead story for the main briefing
        for entry in getattr(parsed_feed, 'entries', [])[:5]:
            try:
                hero_image = ''
                domain = urlparse(entry.get('link', '#')).netloc.replace('www.', '').upper() if entry.get('link') else 'MARKET SOURCE'

                raw_text = ''
                paragraphs = []
                if Article is not None and entry.get('link'):
                    try:
                        art = Article(entry.get('link'))
                        art.download()
                        art.parse()
                        raw_text = getattr(art, 'text', '') or ''
                        hero_image = getattr(art, 'top_image', '') or ''
                    except Exception:
                        raw_text = ''

                if not raw_text and _BeautifulSoup is not None and entry.get('link'):
                    try:
                        r = requests.get(entry.get('link'), timeout=8)
                        soup = _BeautifulSoup(r.content, 'html.parser')
                        for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside', 'form']):
                            node.extract()
                        paragraphs = [p.get_text(' ', strip=True) for p in soup.find_all('p') if len(p.get_text(' ', strip=True)) > 40]
                    except Exception:
                        paragraphs = []

                if not paragraphs and raw_text:
                    paragraphs = [p.strip() for p in raw_text.split('\n') if len(p.strip()) > 40]

                # Prepare curated variables via curator helpers
                article_text_for_sanitize = '\n'.join(paragraphs) if paragraphs else (raw_text or entry.get('summary', ''))
                try:
                    # Preferred path: ask the cognitive engine to format HTML and
                    # preserve the primary hero image. Provide a strict prompt so
                    # returned content is valid HTML with <h2>, <p>, and optional
                    # <img> at the top. If the engine is unavailable or returns
                    # non-HTML, fall back to local sanitizer.
                    ai_system_prompt = (
                        "You are an expert HTML formatter. Given raw article text, return a clean, rights-safe HTML fragment. "
                        "Use <h2> for the main headline and <p> for paragraphs. Do not include <script>, <style>, or external CSS links. "
                        "If a primary hero image URL is provided, include it as an <img> tag at the very top of the returned HTML and preserve the URL. "
                        "Use inline styles only for images (max-width:100%; border-radius:8px; margin-bottom:20px; display:block). Return only the HTML fragment."
                    )
                    ai_user_prompt = "Format the following raw article text into well-structured HTML."
                    clean_html = None
                    try:
                        ai_out = run_ai_task(article_text_for_sanitize, ai_user_prompt, top_image=hero_image)
                        if isinstance(ai_out, str) and (('<p' in ai_out.lower()) or ('<h' in ai_out.lower()) or ('<img' in ai_out.lower())):
                            # Always sanitize AI-produced HTML before using it
                            try:
                                clean_html = sanitize_article_html(ai_out, top_image=hero_image)
                            except Exception:
                                # If sanitization fails for any reason, fall back to conservative sanitizer of raw text
                                clean_html = sanitize_article_html(article_text_for_sanitize, hero_image)
                        else:
                            # If the engine returned unexpected output, fall back
                            clean_html = sanitize_article_html(article_text_for_sanitize, hero_image)
                    except Exception as _e:
                        logger_local.debug('run_ai_task failed or unavailable: %s', _e)
                        clean_html = sanitize_article_html(article_text_for_sanitize, hero_image)
                except Exception as _e:
                    logger_local.debug('sanitize_article_html failed: %s', _e)
                    clean_html = _html.escape(str(article_text_for_sanitize))

                sieve_text = the_gold_sieve(paragraphs) if paragraphs else (entry.get('summary') or "Field operatives point to a rapid consolidation of resources.")
                trajectory = "<br><br>".join(paragraphs[2:6]) if len(paragraphs) > 2 else (paragraphs[0] if paragraphs else '')

                # Build premium HTML fragment using cleaned content
                title_text = (entry.get('title') or f'Radar Sweep: {topic}').strip()
                html_content = f"""
                <div style="font-family: 'Georgia', serif; max-width: 800px; margin: 0 auto; background-color: #0f172a; color: #f8fafc; padding: 40px; border-radius: 8px;">
                    <div style="display: flex; justify-content: space-between; border-bottom: 1px solid #1e293b; padding-bottom: 10px; margin-bottom: 30px; font-family: sans-serif; font-size: 10px; color: #94a3b8; text-transform: uppercase; letter-spacing: 1px;">
                        <span>ISSUE | {topic.upper()}</span>
                        <span>DATE: {datetime.datetime.now().strftime('%Y-%m-%d')}</span>
                    </div>
                    <h1 style="font-size: 24px; color: #f1f5f9; margin-bottom: 20px; line-height: 1.2;">{_html.escape(title_text)}</h1>
                    {f'<img src="{hero_image}" style="width:100%; border-radius:8px; margin-bottom:15px;" />' if hero_image else ''}
                    {clean_html}
                    <blockquote style="border-left: 3px solid #10b981; margin: 0 0 30px 0; padding: 15px 20px; background-color: #1e293b; font-style: italic; color: #94a3b8; line-height: 1.6; font-size: 15px;">"{_html.escape(str(sieve_text))}"</blockquote>
                </div>
                """
                articles.append({'title': title_text, 'html': html_content})
            except Exception as e:
                logger_local.debug('Failed to process feed entry: %s', e)
        return articles
    except Exception as e:
        logger_local.error('generate_article_batch failed: %s', e)
        return []


def seed_reservoir_if_empty(topic):
    logger.info(f"Checking reservoir for topic: {topic}")
    try:
        existing = fetch_one("SELECT COUNT(*) as count FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,))
        if existing and existing.get('count') and int(existing.get('count')) > 0:
            logger.info("Reservoir already has unused content. Skipping seed.")
            return True

        logger.info("Reservoir is empty for topic. Triggering generation...")
        articles = generate_article_batch(topic)

        if not articles:
            logger.warning("No articles generated. Reservoir remains empty.")
            return False

        full_newsletter_html = "<h1 style='text-align:center; color:#38bdf8;'>Your VIP Briefing</h1>"
        for art in articles:
            full_newsletter_html += art.get('html', '')

        try:
            execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, CURRENT_TIMESTAMP)",
                (topic, full_newsletter_html),
                commit=True,
            )
            logger.info("Successfully seeded reservoir with new VIP Briefing.")
            return True
        except Exception:
            logger.error("Failed to persist seeded reservoir item", exc_info=True)
            return False
    except Exception as e:
        logger.error(f"Failed to seed reservoir: {e}")
        return False


# --- Delivery helper ----------------------------------------------
def delivery_agent_send(target_email, subject, html_content):
    """Send email via Resend SDK if available, otherwise fall back to HTTP.
    Always record an entry in `delivery_logs`.
    """
    sender = os.environ.get('SENDER_EMAIL', 'onboarding@resend.dev')
    display = os.environ.get('SENDER_DISPLAY_NAME', 'Silvius Empire')
    api_key = os.environ.get('RESEND_API_KEY', '')

    # Create an initial audit row (best-effort)
    log_id = None
    try:
        log_id = execute_sql(
            """
            INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at)
            VALUES (?, ?, 'pending', ?, CURRENT_TIMESTAMP)
            """,
            (target_email, subject, 'queued'),
            commit=True,
            fetch_lastrowid=True,
        )
    except Exception as e:
        logger.debug('Failed to insert initial delivery log: %s', e)

    # Attempt Resend SDK first if available
    if resend_client:
        try:
            if hasattr(resend_client, 'emails') and hasattr(resend_client.emails, 'send'):
                # SDK call - best-effort
                resp = resend_client.emails.send({
                    'from': f"{display} <{sender}>",
                    'to': target_email,
                    'subject': subject,
                    'html': html_content,
                })
                provider_response = str(resp)
                try:
                    execute_sql(
                        "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                        ('sent', provider_response[:400], log_id),
                        commit=True,
                    )
                except Exception:
                    pass
                return True
        except Exception as e:
            logger.warning('Resend SDK send failed, falling back to HTTP: %s', e)

    # Fallback to HTTP POST to Resend API
    if api_key and api_key.lower() != 'change-me':
        try:
            payload = {
                'from': f"{display} <{sender}>",
                'to': target_email,
                'subject': subject,
                'html': html_content,
            }
            headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'}
            r = requests.post('https://api.resend.com/emails', json=payload, headers=headers, timeout=15)
            status = 'sent' if r.ok else 'failed'
            prov = f"{r.status_code}:{(r.text or '')[:400]}"
            try:
                execute_sql(
                    "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                    (status, prov, log_id),
                    commit=True,
                )
            except Exception:
                pass
            return r.ok
        except Exception as e:
            logger.error('HTTP send to Resend failed: %s', e)
            try:
                execute_sql(
                    "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                    ('failed', str(e)[:400], log_id),
                    commit=True,
                )
            except Exception:
                pass
            return False

    # Simulation / no key
    try:
        sim_resp = f"SIMULATED - {datetime.datetime.utcnow().isoformat()}"
        execute_sql(
            "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
            ('simulated', sim_resp[:400], log_id),
            commit=True,
        )
    except Exception:
        pass
    logger.info('[SIMULATION] Would have sent email to %s', target_email)
    return True


# --- Trial activation (durable fallback) -------------------------
def _enqueue_trial_activation(payload):
    em = (payload.get('email') or '').strip()
    tp = (payload.get('topic') or 'general')
    src = payload.get('source', 'legacy')
    rf = payload.get('referrer', '')

    # Persist to delivery_logs for durable auditing
    try:
        execute_sql(
            "INSERT INTO delivery_logs (email, topic, source, referrer, timestamp, created_at) VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (em, tp, src, rf, int(time.time())),
            commit=True,
        )
    except Exception as e:
        print(f"DB Error: {e}")

    # Attempt live send (best-effort) — fetch or seed content_reservoir and render
    try:
        content_html = None
        article_id = None
        try:
            row = fetch_one(
                "SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1",
                (tp,),
            )
            if row:
                article_id = row.get('id') if isinstance(row, dict) else (row[0] if len(row) > 0 else None)
                content_html = row.get('finished_newsletter') if isinstance(row, dict) else (row[1] if len(row) > 1 else None)
        except Exception as e:
            logger.debug('Reservoir read failed: %s', e)

        # If no unused article, attempt to seed (scrape) then re-query
        if not content_html:
            try:
                seeded = seed_reservoir_if_empty(tp)
                if seeded:
                    row = fetch_one(
                        "SELECT id, finished_newsletter FROM content_reservoir WHERE niche_topic = ? AND is_used = 0 ORDER BY id ASC LIMIT 1",
                        (tp,),
                    )
                    if row:
                        article_id = row.get('id') if isinstance(row, dict) else (row[0] if len(row) > 0 else None)
                        content_html = row.get('finished_newsletter') if isinstance(row, dict) else (row[1] if len(row) > 1 else None)
            except Exception as e:
                logger.warning('Seeding reservoir failed: %s', e)

        # Mark as used and prepare HTML body
        if article_id and content_html:
            try:
                execute_sql("UPDATE content_reservoir SET is_used = 1 WHERE id = ?", (article_id,), commit=True)
            except Exception:
                logger.debug('Failed to mark reservoir item as used')

        try:
            # Generate a URL-safe Base64 token for edition unlock links
            try:
                token = base64.urlsafe_b64encode(f"{em}|{article_id}".encode('utf-8')).decode('utf-8') if em and article_id else ''
            except Exception:
                token = ''
            with app.app_context():
                html_body = render_template('newsletter_premium.html', topic=tp, user_email=em, main_content=(content_html or "<p>Welcome to Silvius.</p>"), token=token)
        except Exception as e:
            logger.warning('Template render failed, falling back to simple HTML: %s', e)
            html_body = content_html or "<p>Welcome to Silvius.</p>"

        subject = f"Silvius Intel: {tp.capitalize()}"
        try:
            delivery_agent_send(em, subject, html_body)
        except Exception as e:
            logger.warning('delivery_agent_send failed: %s', e)
    except Exception as ex:
        logger.exception('_enqueue_trial_activation final send failed: %s', ex)


# --- Routes (subset pulled from the full backup to restore Admin UI) ---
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
    return render_template('admin.html', current_engine_version="v2.1")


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
    now = datetime.datetime.utcnow().isoformat() + 'Z'
    try:
        try:
            existing = fetch_one('SELECT id FROM subscribers WHERE email = ?', (email,))
            if existing:
                execute_sql('UPDATE subscribers SET plan = ?, last_engaged = ?, topic_preference = ? WHERE email = ?', (plan, now, preferred_topic, email), commit=True)
            else:
                execute_sql('INSERT INTO subscribers (email, plan, join_date, last_engaged, status, topic_preference) VALUES (?, ?, ?, ?, ?, ?)', (email, plan, now, now, 'trial', preferred_topic), commit=True)
        except sqlite3.Error as db_err:
            logger.error('Database error during start_trial: %s', db_err)
            return jsonify({'ok': False, 'error': 'database_error', 'detail': str(db_err)}), 500

        # Durability: record delivery/log and enqueue background send
        payload = {'email': email, 'topic': preferred_topic, 'source': data.get('source', 'legacy'), 'referrer': data.get('referrer', '')}
        try:
            t = threading.Thread(target=_enqueue_trial_activation, args=(payload,))
            t.daemon = True
            t.start()
        except Exception:
            _enqueue_trial_activation(payload)

        return jsonify({'ok': True, 'email': email, 'plan': plan}), 200
    except Exception as e:
        logger.exception('start-trial failed')
        return jsonify({'error': 'server_error', 'detail': str(e)}), 500

    # archive list (last 5 used articles)
    archive_rows = query_sql('SELECT id, niche_topic, finished_newsletter, created_at FROM content_reservoir WHERE is_used=1 ORDER BY id DESC LIMIT 5')
    archive_list = []
    for r in archive_rows:
        iid = r.get('id')
        try:
            issue_token = base64.urlsafe_b64encode(f"{email}|{iid}".encode('utf-8')).decode('utf-8') if email else ''
        except Exception:
            issue_token = ''
        raw_html = r.get('finished_newsletter') or ''
        title_text = re.sub('<[^<]+?>', '', raw_html or '')
        title = (title_text.strip()[:80]) if title_text else f'Issue #{iid}'
        archive_list.append({'id': iid, 'token': issue_token, 'title': title, 'date': r.get('created_at')})

    try:
        current_token = base64.urlsafe_b64encode(f"{email}|{article_id}".encode('utf-8')).decode('utf-8') if email and article_id else ''
    except Exception:
        current_token = token or ''

    # Phase 3: render
    return render_template(
        'vip_portal.html',
        user_name=(email.split('@')[0].upper() if email else 'GUEST'),
        email=email,
        member_days=member_days,
        tonio_location="Clearwater Intelligence Hub",
        article_id=article_id,
        article_topic=topic,
        display_date=datetime.datetime.now().strftime('%Y-%m-%d'),
        current_date=datetime.datetime.now().isoformat(),
        article_content=finished_newsletter,
        archive=archive_list,
        token=current_token,
    )


@app.route('/api/stats', methods=['GET'])
def api_stats():
    try:
        subs = scalar('SELECT COUNT(1) FROM subscribers') or 0
    except Exception:
        subs = 0
    return jsonify({'status': 'online', 'subscribers': int(subs), 'revenue_estimate': 0}), 200


@app.route('/api/agent-factory/status', methods=['GET', 'OPTIONS'])
def api_agent_factory_status():
    try:
        return jsonify({'status': 'online', 'factory': 'idle', 'agents': []}), 200
    except Exception as e:
        logger.exception('agent-factory.status mock failed: %s', e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/admin/system-status')
@require_admin_key
def api_admin_system_status():
    try:
        return jsonify({'status': 'online', 'summary': {}, 'checks': []}), 200
    except Exception as e:
        logger.exception('api_admin_system_status failed: %s', e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/admin/force-fill-reservoir', methods=['POST', 'OPTIONS'])
@require_admin_key
def api_admin_force_fill_reservoir():
    try:
        payload = {}
        try:
            payload = request.get_json(silent=True) or request.form.to_dict() or {}
        except Exception:
            payload = {}
        topic = payload.get('topic') or payload.get('niche') or 'General'
        seeded = False
        try:
            seeded = seed_reservoir_if_empty(topic)
        except Exception as e:
            logger.exception('seed_reservoir_if_empty failed: %s', e)
            seeded = False
        return jsonify({'ok': bool(seeded), 'topic': topic}), 200
    except Exception as e:
        logger.exception('api_admin_force_fill_reservoir failed: %s', e)
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/api/cron/trigger', methods=['GET', 'POST', 'OPTIONS'])
def api_cron_trigger():
    try:
        return jsonify({'status': 'triggered', 'message': 'Manual ignition (mock)'}), 200
    except Exception as e:
        logger.exception('api_cron_trigger failed: %s', e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/<path:subpath>', methods=['GET', 'POST', 'OPTIONS'])
def api_catch_all(subpath):
    # Generic fallback to ensure frontend never receives a 404 for /api/*
    try:
        return jsonify({'status': 'online', 'endpoint': f'/api/{subpath}', 'message': 'Mock endpoint active', 'data': {}}), 200
    except Exception as e:
        logger.exception('api_catch_all failed for %s: %s', subpath, e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


# --- Global error handlers (safety net) ---------------------------
@app.errorhandler(404)
def handle_404(err):
    logger.debug('404 handled: %s', err)
    return jsonify({"status": "mock", "message": "Endpoint not yet implemented", "data": []}), 404


@app.errorhandler(500)
def handle_500(err):
    # err may be an Exception or HTTPException; log and return safe JSON
    try:
        logger.exception('Unhandled exception: %s', err)
    except Exception:
        logger.error('Unhandled exception (logging failed)')
    return jsonify({"success": False, "error": "Internal system recovered safely.", "details": str(err)}), 500


if __name__ == '__main__':
    ensure_basic_tables()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=os.environ.get('FLASK_DEBUG', '0') in ('1', 'true', 'True'))
>>>>>>> 74b48e7ab6731a3d63c692d3249e01a3c749f537