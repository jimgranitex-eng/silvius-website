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
            final_prompt += f"IMPORTANT: If a primary hero image URL is provided, include it as an <img> tag at the very top of the returned HTML output and preserve the URL: {top_image}\n\n"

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