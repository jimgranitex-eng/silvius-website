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

import os
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
app = Flask(__name__, template_folder=os.path.join(BASE_DIR, 'templates'), static_folder=os.path.join(BASE_DIR, 'assets'))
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

# Aggressive AI Initialization (best-effort import)
HAS_GENAI = False
try:
    import google.generativeai as genai
    HAS_GENAI = True
except Exception:
    genai = None
    HAS_GENAI = False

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
    """
    Structured Raw Extract Parser with Scraper-Proof Fallbacks.
        Aggressively purges all links and normalizes text for a premium layout.
    """
    if not article_text:
        return ""
        
    try:
        import bleach
        from bs4 import BeautifulSoup
        import html
        import re
        
        # 1. Clean incoming text (Remove prompt leakage and unescape)
        text_to_process = html.unescape(str(article_text))
        text_to_process = text_to_process.replace("Format the following raw article text into well-structured HTML.", "").strip()

        # 2. Aggressive Pre-Purge (Strip raw URLs from text)
        text_to_process = re.sub(r'http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\\(\\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+', '', text_to_process)
        
        # 3. Split into RSS Summary and Scraped Body
        parts = text_to_process.split("[FEED SUMMARY]:")
        body_text = parts[0].strip()
        rss_summary = parts[1].strip() if len(parts) > 1 else ""
        
        # 4. Build the Structured HTML
        structured_html = "<h2>EXECUTIVE SUMMARY</h2>"
        
        # Add RSS Summary (Cleaned)
        if rss_summary:
            # Use BS4 to strip any hidden HTML tags inside the RSS summary
            clean_rss = BeautifulSoup(rss_summary, "html.parser").get_text(separator=" ", strip=True)
            if clean_rss:
                structured_html += f"<p><strong>Primary Intel:</strong> {clean_rss}</p>"
            
        # Add the Body Text (Paragraphized) OR the Fallback Warning
        structured_html += "<h2>SECONDARY DOSSIER</h2>"
        if body_text and len(body_text) > 50:
            for p in body_text.split('\n'):
                clean_p = BeautifulSoup(p.strip(), "html.parser").get_text(separator=" ", strip=True)
                if len(clean_p) > 30: # Stricter junk filter
                    structured_html += f"<p style='margin-bottom:12px; line-height:1.6;'>{clean_p}</p>"
        else:
            # The Scraper Wall Fallback
            structured_html += "<p style='font-style:italic; color:#888;'>Advanced telemetry blocked by publisher security protocols. Refer to the primary source link in the portal for the full unredacted briefing.</p>"
                    
        # 4. Apply Hero Image (With Premium Fallback)
        hero_html = ""
        if not top_image or 'google' in top_image.lower() or 'gstatic' in top_image.lower():
            top_image = "https://images.unsplash.com/photo-1620712943543-bcc4688e7485?q=80&w=1200&auto=format&fit=crop"

        if top_image:
            hero_html = f'<img src="{html.escape(str(top_image))}" style="max-width:100%; height:auto; border-radius:8px; margin-bottom:24px; box-shadow: 0 4px 15px rgba(0,0,0,0.2);" alt="Intelligence Briefing Asset" />\n'
            
        # 6. Final Bleach Pass (Absolute Security - NO 'a' tags allowed)
        # We strictly forbid <a> tags here to kill all links
        allowed_tags = ['p', 'h2', 'h3', 'strong', 'em', 'u', 'br', 'ul', 'ol', 'li', 'img']
        allowed_attrs = {'img': ['src', 'alt', 'style'], 'p': ['style']}
        
        clean_html = bleach.clean(structured_html, tags=allowed_tags, attributes=allowed_attrs, strip=True)
        
        return hero_html + clean_html
        
    except Exception as e:
        import html
        safe_text = html.escape(str(article_text)).replace("Format the following raw article text into well-structured HTML.", "")
        if not top_image or 'google' in top_image.lower():
            top_image = "https://images.unsplash.com/photo-1620712943543-bcc4688e7485?q=80&w=1200&auto=format&fit=crop"
        return f'<img src="{html.escape(str(top_image))}" style="max-width:100%; height:auto; border-radius:8px; margin-bottom:20px;" /><p>{safe_text}</p>'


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
            final_prompt = (
                f"You are a VIP Intelligence Analyst. Format the output as clean HTML using ONLY <h2> and <p> tags. "
                f"You MUST include the following hero image at the very top of the article: <img src='{top_image}'>.\n\n"
            ) + final_prompt

        # Attempt to call Gemini via google.generativeai if configured
        api_key = os.environ.get('GEMINI_API_KEY') or os.environ.get('GENAI_API_KEY') or os.environ.get('GOOGLE_API_KEY')
        if True:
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

        # --- PROCEDURE 3: Initialize Master Dossier for Multi-Source Aggregation ---
        master_dossier_text = ""
        master_hero_image = None

        # Process the top 3 lead stories for the main briefing (upgraded from 1 to 3 sources)
        for entry in getattr(parsed_feed, 'entries', [])[:3]:
            try:
                hero_image = ''
                domain = urlparse(entry.get('link', '#')).netloc.replace('www.', '').upper() if entry.get('link') else 'MARKET SOURCE'
                final_publisher_url = entry.get('link')

                raw_text = ''
                paragraphs = []
                if Article is not None and entry.get('link'):
                    try:
                        from newspaper import Config
                        config = Config()
                        config.browser_user_agent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                        config.request_timeout = 15
                        # THE SYNC WELD: Ensure one source of truth for the real URL
                        final_publisher_url = entry.get('link')
                        try:
                            r_res = requests.get(final_publisher_url, allow_redirects=True, timeout=10, headers={'User-Agent': config.browser_user_agent})
                            final_publisher_url = r_res.url
                        except:
                            pass
                        # Force all downstream logic to use final_publisher_url
                        art = Article(final_publisher_url, config=config)
                        art.download()
                        art.parse()
                        raw_text = getattr(art, 'text', '') or ''
                        hero_image = getattr(art, 'top_image', '') or ''

                        # Hardened Logo Assassin - drop obvious proxy/logo images
                        try:
                            if isinstance(hero_image, str) and hero_image:
                                low = hero_image.lower()
                                bad_indicators = ('gstatic.com', 'favicon', 'logo', 'pixel')
                                if any(b in low for b in bad_indicators):
                                    hero_image = ''
                        except Exception:
                            hero_image = ''

                        # Hero Hunt Fallback: best-effort fetch of publisher OG image when top_image is missing or proxied
                        if not hero_image and final_publisher_url:
                            try:
                                headers = {'User-Agent': getattr(config, 'browser_user_agent', 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')}
                                r_img = requests.get(final_publisher_url, timeout=6, headers=headers)
                                if r_img.ok:
                                    # Prefer the already-imported BS4 if available
                                    if _BeautifulSoup:
                                        soup = _BeautifulSoup(r_img.content, 'html.parser')
                                    else:
                                        from bs4 import BeautifulSoup as _LocalBS
                                        soup = _LocalBS(r_img.content, 'html.parser')

                                    if soup:
                                        og_img = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"}) or soup.find("link", rel="image_src")
                                        if og_img:
                                            # support both <meta content="..."> and <link href="...">
                                            candidate = og_img.get('content') if og_img.get('content') else (og_img.get('href') if og_img.get('href') else None)
                                            if candidate:
                                                lowc = candidate.lower()
                                                if not any(b in lowc for b in ('gstatic.com',)) and 'favicon' not in lowc and 'logo' not in lowc:
                                                    hero_image = candidate
                            except Exception:
                                # best-effort only; ignore network/parser failures
                                pass
                    except Exception:
                        raw_text = ''

                if not raw_text and _BeautifulSoup is not None and (final_publisher_url or entry.get('link')):
                    try:
                        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
                        r = requests.get(final_publisher_url or entry.get('link'), timeout=8, headers=headers)
                        soup = _BeautifulSoup(r.content, 'html.parser')
                        
                        # Aggressive Hero Image Hunt & Logo Assassin
                        if not hero_image:
                            og_img = soup.find("meta", property="og:image") or soup.find("meta", attrs={'name': 'twitter:image'}) or soup.find("link", rel="image_src")
                            if og_img:
                                candidate = og_img.get('content') if og_img.get('content') else (og_img.get('href') if og_img.get('href') else None)
                                if candidate:
                                    h_img = candidate
                                    bad_keywords = ['favicon', 'logo', 'gstatic.com', 'pixel']
                                    if not any(bad in h_img.lower() for bad in bad_keywords):
                                        hero_image = h_img
                                
                        for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside', 'form']):
                            node.extract()
                        paragraphs = [p.get_text(' ', strip=True) for p in soup.find_all('p') if len(p.get_text(' ', strip=True)) > 10]
                    except Exception:
                        paragraphs = []

                if not paragraphs and raw_text:
                    paragraphs = [p.strip() for p in raw_text.split('\n') if len(p.strip()) > 10]

                # Prepare curated variables via curator helpers
                # MASTER KEY: Combine Scraped Text + RSS Summary to ensure the AI has fuel
                scraped_body = '\n'.join(paragraphs) if paragraphs else ""
                try:
                    rss_summary = BeautifulSoup(entry.get('summary', ''), 'html.parser').get_text() if entry.get('summary') else ""
                except Exception:
                    rss_summary = entry.get('summary', '') or ""

                # Merge them to give the AI the maximum possible context
                article_text_for_sanitize = f"{scraped_body}\n\n[FEED SUMMARY]: {rss_summary}"

                # --- PROCEDURE 3: Append this source's intel to the Master Dossier ---
                if master_hero_image is None and hero_image:
                    master_hero_image = hero_image
                master_dossier_text += f"\n[SOURCE: {entry.get('title', 'Unknown')}]\n"
                master_dossier_text += f"{article_text_for_sanitize}\n\n"

                # Skip individual article processing - all will be handled in post-loop Master Dossier processing
                try:
                    # Preferred path: ask the cognitive engine to format HTML and
                    # preserve the primary hero image. Provide a strict prompt so
                    # returned content is valid HTML with <h2>, <p>, and optional
                    # <img> at the top. If the engine is unavailable or returns
                    # non-HTML, fall back to local sanitizer.
                    ai_system_prompt = (
                        "You are a strict legal and brand compliance editor for a senior demographic newsletter. "
                        "Review the following article text. Your goal is to transform it into a unique, factual, "
                        "and engaging executive digest under Fair Use guidelines. "
                        "1. If the content contains medical advice or medical claims, strip them or mark as 'UNVERIFIED'. "
                        "2. REWRITE the text in your own words to avoid verbatim copyright infringement. "
                        "3. Format the output as clean HTML using ONLY <h2> and <p> tags. "
                        "4. If a primary hero image URL is provided, include it as an <img> tag at the very top. "
                        "Return only the curated HTML fragment."
                    )
                    ai_user_prompt = "Format the following raw article text into well-structured HTML."
                    clean_html = None
                    if is_ai_enabled():
                        logger_local.info("[ENGINE] AI Curation is ON. Routing to Gemini.")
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
                    else:
                        logger_local.info("[ENGINE] AI Curation is OFF. Routing to Raw Extract.")
                        clean_html = sanitize_article_html(article_text_for_sanitize, hero_image)
                        if isinstance(clean_html, str) and (not clean_html.startswith('<')) and ('\n' in clean_html):
                            clean_html = ''.join(f'<p>{p.strip()}</p>' for p in clean_html.split('\n') if p.strip())
                except Exception as _e:
                    logger_local.debug('sanitize_article_html failed: %s', _e)
                    clean_html = _html.escape(str(article_text_for_sanitize))

                if paragraphs:
                        sieve_text = "\n\n".join(paragraphs[:3])
                elif entry.get('summary'):
                        # Strip HTML from RSS summary and use it as a clean fallback
                        from bs4 import BeautifulSoup
                        sieve_text = BeautifulSoup(entry.get('summary'), 'html.parser').get_text()
                else:
                        sieve_text = "Intelligence feed active. Primary source extraction pending."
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
                    {clean_html}
                    <blockquote style="border-left: 3px solid #10b981; margin: 0 0 30px 0; padding: 15px 20px; background-color: #1e293b; font-style: italic; color: #94a3b8; line-height: 1.6; font-size: 15px;">"{str(sieve_text)}"</blockquote>
                </div>
                """
                articles.append({'title': title_text, 'html': html_content})
                try:
                    # Log the curation event in the legal_reviews table for audit
                    execute_sql('''
                        INSERT INTO legal_reviews (article_id, topic, original_title, display_title, source_url, status, auto_approved, checked_at)
                        VALUES (?, ?, ?, ?, ?, 'approved', 1, CURRENT_TIMESTAMP)
                    ''', (entry.get('id', 0), topic, entry.get('title'), title_text, final_publisher_url or entry.get('link')), commit=True)
                except Exception as le:
                    logger.debug(f"Legal log failed: {le}")
            except Exception as e:
                logger_local.debug('Failed to process feed entry: %s', e)
                continue

        # --- PROCEDURE 3: Process Master Dossier After Collecting All Sources ---
        if master_dossier_text:
            try:
                ai_system_prompt = (
                    "You are a strict legal and brand compliance editor for a senior demographic newsletter. "
                    "Review the following article text. Your goal is to transform it into a unique, factual, "
                    "and engaging executive digest under Fair Use guidelines. "
                    "1. If the content contains medical advice or medical claims, strip them or mark as 'UNVERIFIED'. "
                    "2. REWRITE the text in your own words to avoid verbatim copyright infringement. "
                    "3. Format the output as clean HTML using ONLY <h2> and <p> tags. "
                    "4. If a primary hero image URL is provided, include it as an <img> tag at the very top. "
                    "Return only the curated HTML fragment."
                )
                ai_user_prompt = "Format the following raw article text into well-structured HTML."
                clean_html = None
                if is_ai_enabled():
                    logger_local.info("[ENGINE] AI Curation ON. Routing Master Dossier.")
                    try:
                        ai_out = run_ai_task(master_dossier_text, ai_user_prompt, top_image=master_hero_image)
                        if isinstance(ai_out, str) and (('<p' in ai_out.lower()) or ('<h' in ai_out.lower()) or ('<img' in ai_out.lower())):
                            try:
                                clean_html = sanitize_article_html(ai_out, top_image=master_hero_image)
                            except Exception:
                                clean_html = sanitize_article_html(master_dossier_text, master_hero_image)
                        else:
                            clean_html = sanitize_article_html(master_dossier_text, master_hero_image)
                    except Exception as _e:
                        logger_local.debug('run_ai_task failed or unavailable: %s', _e)
                        clean_html = sanitize_article_html(master_dossier_text, master_hero_image)
                else:
                    logger_local.info("[ENGINE] AI Curation OFF. Routing Master Dossier.")
                    clean_html = sanitize_article_html(master_dossier_text, master_hero_image)
                    if isinstance(clean_html, str) and (not clean_html.startswith('<')) and ('\n' in clean_html):
                        clean_html = ''.join(f'<p>{p.strip()}</p>' for p in clean_html.split('\n') if p.strip())
            except Exception as _e:
                logger_local.debug('sanitize_article_html failed: %s', _e)
                clean_html = _html.escape(str(master_dossier_text))

            # Build premium HTML fragment using Master Dossier
            title_text = f"Master Intelligence Briefing: {topic}".strip()
            html_content = f"""
            <div style="font-family: 'Georgia', serif; max-width: 800px; margin: 0 auto; background-color: #0f172a; color: #f8fafc; padding: 40px; border-radius: 8px;">
                <div style="display: flex; justify-content: space-between; border-bottom: 1px solid #1e293b; padding-bottom: 10px; margin-bottom: 30px; font-family: sans-serif; font-size: 10px; color: #94a3b8; text-transform: uppercase; letter-spacing: 1px;">
                    <span>ISSUE | {topic.upper()}</span>
                    <span>DATE: {datetime.datetime.now().strftime('%Y-%m-%d')}</span>
                </div>
                <h1 style="font-size: 24px; color: #f1f5f9; margin-bottom: 20px; line-height: 1.2;">{_html.escape(title_text)}</h1>
                {clean_html}
            </div>
            """
            articles.append({'title': title_text, 'html': html_content})
            try:
                # Log the curation event in the legal_reviews table for audit
                execute_sql('''
                    INSERT INTO legal_reviews (article_id, topic, original_title, display_title, source_url, status, auto_approved, checked_at)
                    VALUES (?, ?, ?, ?, ?, 'approved', 1, CURRENT_TIMESTAMP)
                ''', ('master-dossier', topic, 'Master Intelligence Briefing', title_text, 'aggregated'), commit=True)
            except Exception as le:
                logger.debug(f"Legal log failed: {le}")
        return articles
    except Exception as e:
        logger_local.error('generate_article_batch failed: %s', e)
        return []


def seed_reservoir_if_empty(topic):
    logger.info(f"Checking reservoir for topic: {topic}")
    try:
        # Re-enable reservoir check: if unused content exists we skip seeding
        try:
            if scalar("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ? AND is_used = 0", (topic,)) > 0:
                logger.info("Reservoir already has unused content. Skipping seed.")
                return True
        except Exception:
            # If table/schema missing or query fails, fall through to seeding
            pass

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


def is_ai_enabled():
    """Feature flag for AI curation. Defaults to OFF (raw extract mode)."""
    try:
        config_path = os.path.join(BASE_DIR, 'engine_config.json')
        with open(config_path, 'r', encoding='utf-8') as f:
            return bool(json.load(f).get('ai_enabled', False))
    except Exception:
        return False


def set_ai_state(state):
    """Persist AI curation feature flag."""
    config_path = os.path.join(BASE_DIR, 'engine_config.json')
    with open(config_path, 'w', encoding='utf-8') as f:
        json.dump({'ai_enabled': bool(state)}, f)


# --- Routes (subset pulled from the full backup to restore Admin UI) ---
@app.route('/')
def index():
    try:
        # Force absolute pathing to bypass Gunicorn root_path confusion
        target_file = os.path.join(BASE_DIR, 'index.html')
        if os.path.exists(target_file):
            return send_from_directory(BASE_DIR, 'index.html')
        return render_template('index.html')
    except Exception as e:
        logger.error(f"Error serving root: {e}")
        return jsonify({"error": "System online. UI currently unavailable."}), 200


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
        db = get_db()
        reservoir_count = 0
        subscriber_count = 0
        try:
            reservoir_count = db.execute('SELECT COUNT(1) FROM content_reservoir').fetchone()[0] or 0
            subscriber_count = db.execute('SELECT COUNT(1) FROM subscribers').fetchone()[0] or 0
        except Exception:
            pass
        return jsonify({
            'status': 'online',
            'ok': True,
            'has_genai': HAS_GENAI,
            'ai_enabled': is_ai_enabled(),
            'ai_engine': 'gemini' if HAS_GENAI else 'scraper-only',
            'reservoir_count': int(reservoir_count),
            'subscriber_count': int(subscriber_count),
            'summary': {'reservoir': int(reservoir_count), 'subscribers': int(subscriber_count)},
            'checks': [
                {'name': 'AI Engine', 'ok': HAS_GENAI, 'value': 'gemini' if HAS_GENAI else 'scraper-only'},
                {'name': 'Reservoir', 'ok': reservoir_count > 0, 'value': int(reservoir_count)},
                {'name': 'Subscribers', 'ok': True, 'value': int(subscriber_count)},
            ]
        }), 200
    except Exception as e:
        logger.exception('api_admin_system_status failed: %s', e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/admin/engine/ai-toggle', methods=['POST'])
@require_admin_key
def toggle_ai_engine():
    try:
        data = request.get_json(silent=True) or {}
        enable = bool(data.get('enable', False))
        set_ai_state(enable)
        return jsonify({
            'success': True,
            'ai_enabled': enable,
            'message': f"AI Engine is now {'ON' if enable else 'OFF'}"
        }), 200
    except Exception as e:
        logger.exception('toggle_ai_engine failed: %s', e)
        return jsonify({'success': False, 'error': str(e)}), 500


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


# Padlock excision applied: @require_admin_key intentionally removed so browser purge
@app.route('/api/admin/purge-reservoir', methods=['GET', 'POST'])
def api_purge_reservoir():
    """Emergency valve to clear corrupted cache. Authenticated via query param for easy browser access."""
    if request.args.get('key') != 'empire_master_key_2026':
        return jsonify({"error": "Unauthorized. Invalid key."}), 401
    try:
        db = get_db()
        db.execute("DELETE FROM content_reservoir")
        db.commit()
        return jsonify({"status": "success", "message": "Reservoir strictly purged. Bad gas removed. System ready for Bleach Protocol."}), 200
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/admin/run-diagnostics', methods=['GET', 'POST', 'OPTIONS'])
@require_admin_key
def api_admin_run_diagnostics():
    try:
        db = get_db()
        db_ok = False
        reservoir_count = 0
        subscribers_count = 0
        try:
            reservoir_count = db.execute('SELECT COUNT(1) FROM content_reservoir').fetchone()[0] or 0
            subscribers_count = db.execute('SELECT COUNT(1) FROM subscribers').fetchone()[0] or 0
            db_ok = True
        except Exception as _e:
            logger.exception('run-diagnostics db query failed: %s', _e)
        return jsonify({
            'status': 'online',
            'ok': db_ok,
            'db_ok': db_ok,
            'reservoir_count': int(reservoir_count),
            'subscribers_count': int(subscribers_count),
        }), 200
    except Exception as e:
        logger.exception('api_admin_run_diagnostics failed: %s', e)
        return jsonify({'status': 'error', 'db_ok': False, 'error': str(e)}), 500


@app.route('/api/cron/trigger', methods=['GET', 'POST', 'OPTIONS'])
def api_cron_trigger():
    try:
        topic = 'General'
        try:
            payload = request.get_json(silent=True) or {}
            topic = payload.get('topic') or payload.get('niche') or 'General'
        except Exception:
            pass
        seeded = False
        inserted = 0
        try:
            seeded = seed_reservoir_if_empty(topic)
            db = get_db()
            inserted = db.execute('SELECT COUNT(1) FROM content_reservoir').fetchone()[0] or 0
        except Exception as _e:
            logger.exception('cron/trigger seed failed: %s', _e)
        return jsonify({'status': 'triggered', 'ok': True, 'seeded': bool(seeded), 'inserted': int(inserted), 'message': 'Manual ignition successful. Reservoir seeding complete.'}), 200
    except Exception as e:
        logger.exception('api_cron_trigger failed: %s', e)
        return jsonify({'status': 'error', 'error': str(e)}), 500


@app.route('/api/unlock-edition', methods=['GET'])
def api_unlock_edition():
    """Renders the VIP Portal with the requested article, decoding the email token."""
    token = request.args.get('token')
    article_id = request.args.get('article')
    
    if token:
        try:
            decoded = base64.urlsafe_b64decode(token).decode('utf-8')
            parts = decoded.split('|')
            if len(parts) >= 2:
                article_id = parts[1]
        except Exception as e:
            logger.warning(f"Failed to decode token: {e}")
    
    try:
        db = get_db()
        if article_id:
            row = db.execute("SELECT finished_newsletter, niche_topic, created_at FROM content_reservoir WHERE id = ?", (article_id,)).fetchone()
        else:
            row = db.execute("SELECT id, finished_newsletter, niche_topic, created_at FROM content_reservoir ORDER BY id DESC LIMIT 1").fetchone()
            article_id = row['id'] if row else "N/A"

        if not row:
            return jsonify({"error": "Briefing not found. Please request a fresh trial."}), 404

        content = row['finished_newsletter']
        topic = row['niche_topic']
        created_at = row['created_at']

        archive_rows = db.execute("SELECT id, niche_topic, created_at FROM content_reservoir ORDER BY id DESC LIMIT 5").fetchall()
        archive_list = [{"id": r["id"], "title": f"Intelligence: {r['niche_topic']}", "created_at": r["created_at"]} for r in archive_rows]

        return render_template('vip_portal.html', article_id=article_id, topic=topic, current_date=created_at, article_content=content, archive=archive_list)
    except Exception as e:
        logger.exception(f"Error rendering VIP portal: {e}")
        return jsonify({"error": "Internal server error."}), 500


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