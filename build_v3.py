#!/usr/bin/env python3
"""
build_v3.py — Constructs APP_V3_COMPILED.py
- Injects missing globals block after imports
- Restores premium builder v4 else: block
- Leaves all routes, delivery, admin, stripe intact
- Does NOT modify app.py
"""
import os

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE, 'app.py')
OUT = os.path.join(BASE, 'APP_V3_COMPILED.py')

with open(SRC, 'r', encoding='utf-8') as f:
    lines = f.readlines()

print(f"Source: {len(lines)} lines")
print(f"Line 25 (idx 24): {lines[24].rstrip()}")
print(f"Line 27 (idx 26): {lines[26].rstrip()}")
print(f"Line 1000 (idx 999): {lines[999].rstrip()}")
print(f"Line 1001 (idx 1000): {lines[1000].rstrip()}")
print(f"Line 1129 (idx 1128): {lines[1128].rstrip()}")
print(f"Line 1130 (idx 1129): {lines[1129].rstrip()}")

# ===========================================================
# GLOBALS BLOCK — Everything that was stripped in commit 2727057
# ===========================================================
GLOBALS_BLOCK = '''
# ============================================================
# V3 RESTORED GLOBALS — All connectors plugged back in.
# Stripped during wipe commit 2727057. Restored here.
# MUST appear before any module-level code that references them.
# ============================================================

# --- Optional third-party feature flags (fail-safe imports) ---
HAS_RESEND = False
HAS_CELERY = False
HAS_REDIS = False
HAS_STRIPE = False

try:
    import resend as _resend_pkg
    HAS_RESEND = True
except Exception:
    _resend_pkg = None

try:
    from celery import Celery
    HAS_CELERY = True
except Exception:
    Celery = None

try:
    import redis as _redis_pkg
    HAS_REDIS = True
except Exception:
    _redis_pkg = None

try:
    import stripe
    HAS_STRIPE = True
    stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')
except ImportError:
    HAS_STRIPE = False

# --- App & Logging -------------------------------------------------
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(BASE_DIR, 'empire_customers.db')

app = Flask(__name__, template_folder=os.path.join(BASE_DIR, 'templates'), static_folder=os.path.join(BASE_DIR, 'assets'))
CORS(app, resources={r"/*": {"origins": "*"}}, supports_credentials=True)
app.secret_key = os.environ.get('FLASK_SECRET_KEY') or os.environ.get('ADMIN_COOKIE_SECRET') or 'dev-silvius-secret'

CURRENT_ENGINE_VERSION = os.environ.get('CURRENT_ENGINE_VERSION') or 'XNS_v3.0 | PremiumBuilder Restored | AllConnectors | 2026-05-13'

LOGO_KILL_LIST = (
    'googleusercontent.com',
    'gstatic.com',
)

'''

# ===========================================================
# PREMIUM BUILDER V4 — Restored from commit 2727057 deletion
# Replaces stub lines 1001-1129 in current app.py
# ===========================================================
PREMIUM_V4 = '''                logger_local.info("[ENGINE] AI Curation OFF. Enhanced Raw Magazine Builder v4 active.")

                newsletter_html = ""
                processed_count = 0
                image_rejected_count = 0

                def extract_clean_paragraphs(raw_text):
                    """Extract clean paragraphs from raw HTML/text using BS4 or regex fallback."""
                    if not raw_text:
                        return []
                    try:
                        if _BeautifulSoup:
                            soup = _BeautifulSoup(raw_text, 'html.parser')
                        else:
                            from bs4 import BeautifulSoup as _LocalBS
                            soup = _LocalBS(raw_text, 'html.parser')
                    except Exception:
                        try:
                            from bs4 import BeautifulSoup as _LocalBS
                            soup = _LocalBS(raw_text, 'html.parser')
                        except Exception:
                            import re as _re
                            text = _re.sub(r'<[^>]+>', '', str(raw_text))
                            paras = [p.strip() for p in text.split('\\n') if len(p.strip()) > 40]
                            return paras[:12]
                    text = soup.get_text(separator='\\n')
                    paragraphs = [p.strip() for p in text.split('\\n') if len(p.strip()) > 40]
                    return paragraphs[:12]

                # Primary Dossier - Executive Summary style
                if newsletter_sections:
                    primary = newsletter_sections[0]
                    primary['clean_paragraphs'] = extract_clean_paragraphs(primary.get('raw_text', ''))
                    display_image, _ = validate_and_select_image(primary.get('image'), topic=topic)
                    key_signal = the_gold_sieve(primary['clean_paragraphs']) if primary['clean_paragraphs'] else "Significant developments reported."

                    p_title = primary['title']
                    p_body = ' '.join(primary['clean_paragraphs'][:4])
                    p_detail = ' '.join(primary['clean_paragraphs'][4:10])
                    p_img_html = f\'<img src="{display_image}" alt="Hero" style="max-width:100%; border-radius:12px; margin:20px 0 25px;">\' if display_image else ""

                    primary_html = (
                        \'<div class="primary-dossier" style="margin-bottom:40px;">\'
                        + f\'<h1 style="color:#00ffc3; font-size:28px;">{p_title}</h1>\'
                        + p_img_html
                        + \'<div class="executive-summary" style="background:#1a2634; padding:24px; border-radius:8px; border-left:5px solid #00ffc3;">\'
                        + \'<h2 style="margin-top:0; color:#e0e0e0;">Executive Intelligence Summary</h2>\'
                        + f\'<p><strong>Key Signal:</strong> {key_signal}</p>\'
                        + f\'<p style="color:#cbd5e1;">{p_body}</p>\'
                        + \'</div>\'
                        + f\'<div style="margin-top:25px; line-height:1.7; color:#e0e0e0;">{p_detail}</div>\'
                        + \'</div>\'
                    )
                    newsletter_html += primary_html
                    processed_count += 1

                # Secondary Intelligence Cards
                if len(newsletter_sections) > 1:
                    newsletter_html += \'<h2 style="color:#00ffc3; margin:40px 0 20px;">Additional Sector Signals</h2><div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(300px,1fr)); gap:20px;">\'
                    for article in newsletter_sections[1:4]:
                        article['clean_paragraphs'] = extract_clean_paragraphs(article.get('raw_text', ''))
                        sec_img, _ = validate_and_select_image(article.get('image'), topic=topic)
                        clean_snippet = ' '.join(article['clean_paragraphs'][:5])[:550] + '...' if article['clean_paragraphs'] else ''
                        si_html = f\'<img src="{sec_img}" style="width:100%; border-radius:8px; margin-bottom:15px;">\' if sec_img else ""
                        newsletter_html += (
                            \'<div class="intel-card" style="background:#16202d; padding:20px; border-radius:10px;">\'
                            + si_html
                            + f\'<h3 style="margin:0 0 12px; color:#e0e0e0;">{article["title"]}</h3>\'
                            + f\'<p style="line-height:1.6; color:#ccc;">{clean_snippet}</p>\'
                            + \'</div>\'
                        )
                        processed_count += 1
                    newsletter_html += \'</div>\'

                # Operator Bonus / Actionable Intel
                newsletter_html += (
                    \'<div class="operator-bonus" style="background:#1f2a3c; padding:28px; border-radius:12px; margin:40px 0; border:1px solid #334455;">\'
                    + \'<h2 style="color:#00ffc3;">&#128269; Operator Intel Brief</h2>\'
                    + f\'<p style="color:#e0e0e0;"><strong>Actionable Takeaway:</strong> {topic} sector shows continued momentum. Focus on premium positioning, renovation trends, and consumer sentiment shifts.</p>\'
                    + \'<div style="background:#0f1824; padding:16px; border-radius:6px; margin-top:16px; color:#cbd5e1;"><strong>Watch List:</strong> Major project announcements &#8226; Regulatory moves &#8226; High-end consumer behavior</div>\'
                    + \'</div>\'
                )

                finished_newsletter = (
                    \'<div class="silvius-briefing" style="font-family:system-ui,Arial,sans-serif; max-width:680px; margin:0 auto; color:#e0e0e0; line-height:1.65; background:#0a0f1a; padding:32px; border-radius:8px;">\'
                    + f\'<h1 style="text-align:center; color:#00ffc3;">Master Intelligence Briefing: {topic}</h1>\'
                    + newsletter_html
                    + \'<p style="text-align:center; color:#666; margin-top:50px; font-size:14px;">Intelligence assembled from verified open sources &#8226; For authorized recipients only</p>\'
                    + \'</div>\'
                )

                logger_local.info(f"Enhanced Magazine Builder v4: Processed={processed_count} articles")
                clean_html = finished_newsletter

'''

# ===========================================================
# ASSEMBLE THE FILE
# ===========================================================
output_parts = []

# Part 1: Imports (lines 1-25, Python index 0-24)
output_parts.extend(lines[:25])

# Part 2: Globals block
output_parts.append(GLOBALS_BLOCK)

# Part 3: Functions through the else: line (lines 27-1000, Python index 26-999)
output_parts.extend(lines[26:1000])

# Part 4: Premium builder v4 body
output_parts.append(PREMIUM_V4)

# Part 5: Remainder (lines 1130+, Python index 1129+)
output_parts.extend(lines[1129:])

with open(OUT, 'w', encoding='utf-8') as f:
    f.writelines(output_parts)

total = sum(1 for _ in open(OUT, encoding='utf-8'))
print(f"SUCCESS: {OUT} written ({total} lines)")

# Quick syntax check
import py_compile
try:
    py_compile.compile(OUT, doraise=True)
    print("SYNTAX CHECK: PASSED")
except py_compile.PyCompileError as e:
    print(f"SYNTAX CHECK FAILED: {e}")
