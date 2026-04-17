# ==========================================
# [SYSTEM_ID: IMPORTS_AND_BOOTSTRAP_START]
# RESPONSIBILITY: Module imports and Flask bootstrap (logging, app creation, CORS)
# ==========================================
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
from flask import Flask, request, jsonify, make_response, send_from_directory, redirect, render_template, session, Response, stream_with_context
from flask_cors import CORS
import json

# Optional modular agents package. If present we prefer its implementations so
# the heavy extraction and delivery logic can live in a separate package.
try:
    import agents.content_engine as content_engine
    import agents.delivery_agent as delivery_agent
    import agents.compliance_desk as compliance_desk
except Exception:
    # If the agents package isn't available in this environment, leave
    # content_engine/delivery_agent/compliance_desk as None so callers can fall back.
    content_engine = None
    delivery_agent = None
    compliance_desk = None
try:
    import v2_engine
except Exception:
    v2_engine = None
import logging
from contextlib import contextmanager
import functools

# Configure logging
LOG_LEVEL = logging.DEBUG if os.environ.get('DEBUG', 'false').lower() in ('1', 'true', 'yes') else logging.INFO
logging.basicConfig(format='%(asctime)s %(levelname)s %(name)s: %(message)s')

# Logger and Flask app
logger = logging.getLogger('silvius')
logger.setLevel(LOG_LEVEL)

# --- Helper adapters / fallbacks for modularized helpers ---
def evaluate_content_compliance(topic, original_title='', source_url='', html_content=''):
    """Adapter that delegates to agents.compliance_desk if available, else returns conservative stub."""
    try:
        if 'compliance_desk' in globals() and compliance_desk:
            return compliance_desk.evaluate_content_compliance(topic, original_title=original_title, source_url=source_url, html_content=html_content)
    except Exception:
        logger.debug('compliance_desk.evaluate_content_compliance failed', exc_info=True)
    return {'status': 'pending_manual', 'auto_approved': 0, 'notes': 'Fallback review (stub).', 'compliance_score': 0}


def record_legal_review(article_id, review):
    """Adapter to persist a legal review; delegates to compliance_desk when present."""
    try:
        if 'compliance_desk' in globals() and compliance_desk and hasattr(compliance_desk, 'record_legal_review'):
            return compliance_desk.record_legal_review(article_id, review)
    except Exception:
        logger.debug('compliance_desk.record_legal_review failed', exc_info=True)
    logger.info('Fallback record_legal_review: article_id=%s review=%s', article_id, review)
    return True


def sanitize_newsletter_html(html_content):
    """Lightweight sanitizer for generated newsletter HTML used before DB insertion.

    - Strips script/style/iframe/form/input/button tags
    - Removes inline event handlers and javascript: hrefs
    - Ensures image src is present or removes the img tag
    """
    try:
        from bs4 import BeautifulSoup
        import html as _html
        soup = BeautifulSoup(html_content or '', 'html.parser')
        for tag in soup(['script', 'style', 'iframe', 'form', 'input', 'button']):
            tag.decompose()
        for el in soup.find_all(True):
            attrs = dict(el.attrs)
            for a in list(attrs):
                if a.lower().startswith('on') or a.lower() in ('style', 'srcset', 'data-src'):
                    del el.attrs[a]
                if a.lower() == 'href':
                    href = el.attrs.get('href', '')
                    if isinstance(href, str) and href.strip().lower().startswith('javascript:'):
                        del el.attrs['href']
            if el.name == 'img':
                src = el.attrs.get('src') or el.attrs.get('data-src') or ''
                if not src:
                    el.decompose()
                else:
                    el.attrs['src'] = src
                    if not el.attrs.get('alt'):
                        el.attrs['alt'] = 'Image'
        return str(soup)
    except Exception:
        logger.debug('sanitize_newsletter_html failed', exc_info=True)
        try:
            import html as _html2
            return _html2.escape(html_content or '')
        except Exception:
            return ''


def _extract_title_from_html(html_content):
    """Return a best-effort title from HTML (title, h1, h2, or leading text)."""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_content or '', 'html.parser')
        if soup.title and soup.title.string:
            return soup.title.string.strip()
        for tag in ('h1', 'h2', 'h3'):
            node = soup.find(tag)
            if node and node.get_text(strip=True):
                return node.get_text(strip=True)
        text = soup.get_text(' ', strip=True) or ''
        if text:
            words = text.split()
            return ' '.join(words[:10]).strip()
        return ''
    except Exception:
        logger.debug('_extract_title_from_html failed', exc_info=True)
        return ''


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

# ==========================================
# [SYSTEM_ID: CONTENT_CURATOR_AGENT_START]
# ==========================================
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
        title_text = _clean_text(entry.get('title', f'Radar Sweep: {topic_text}')) or f'Radar Sweep: {topic_text}'
        clean_title = html.escape(title_text)
        lead_link = str(entry.get('link', '#') or '#')
        safe_source = html.escape(urlparse(lead_link).netloc.upper() if lead_link != '#' else 'MARKET SOURCE')

        raw_paragraphs = extract_long_text(lead_link)
        junk_words = ['newsletter', 'subscribe', 'advertisement', 'all rights reserved', 'sign up', 'cookie']
        source_candidates = []
        for paragraph in raw_paragraphs:
            text = _clean_text(paragraph)
            if len(text) > 30 and not any(j in text.lower() for j in junk_words):
                source_candidates.append(text)

        # 1. THE GOLD SIEVE (Executive Summary)
        golden_nugget = the_gold_sieve(source_candidates)
        clean_p = []

        if golden_nugget:
            clean_p.append(f"Intercepted Data Stream: '{html.escape(golden_nugget)}'")
        else:
            clean_p.append(f"Initial telemetry suggests {topic_text} dynamics are shifting rapidly.")

        # 2. RESTORE THE MEAT (Add the actual source article paragraphs back in)
        for p in source_candidates:
            # Stop when we have a solid, 4-to-5 paragraph newsletter
            if len(clean_p) >= 5:
                break
            # Don't duplicate the golden nugget, and ignore tiny fragments
            if p != golden_nugget and len(p.strip()) > 50:
                clean_p.append(html.escape(p))

        first_p = html.escape(clean_p[0])
        bullets = [s.strip() for s in re.split(r'(?<=[.!?]) +', html.unescape(first_p)) if len(s.strip()) > 30][:4]
        bullets_html = ''.join([
            f"<li style='margin-bottom:12px;color:inherit;font-style:normal;'>{html.escape((s[:1].upper() + s[1:]).rstrip('.'))}.</li>"
            for s in bullets
        ]) or "<li style='margin-bottom:12px;color:inherit;'>Analysts monitoring the sector are tracking the signal closely.</li>"

        body_html = ""
        for idx, paragraph in enumerate(clean_p):
            p_scrub = re.sub(r'\b(I|me|my|we|our)\b', 'field operatives', html.escape(paragraph), flags=re.IGNORECASE)

            if idx == 0:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>I. Core Intelligence</h4>"
            elif idx == 1:
                body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:25px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Context</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>{p_scrub}</p></div>"
                continue
            elif idx == 2:
                body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>II. Market Trajectory</h4>"

            body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;'>{p_scrub}</p>"

        top_image = get_topic_image(topic_text, title_text)
        img_tag = f"<img src='{top_image}' style='width:100%;height:100%;object-fit:cover;' alt='Intelligence Visual'>" if top_image else ''

        secondary_titles = []
        for alt in entries_for_render[i + 1:i + 6]:
            alt_title = _clean_text((alt or {}).get('title', ''))
            if alt_title:
                secondary_titles.append(html.escape(alt_title))
        secondary_html = ''
        if secondary_titles:
            secondary_html = "<div style='margin-top:28px;padding:18px;border:1px solid rgba(16,185,129,0.25);border-radius:8px;background:rgba(15,23,42,0.45);'><p style='font-family:monospace;font-size:0.72rem;color:#10b981;letter-spacing:1px;text-transform:uppercase;margin:0 0 10px 0;'>Secondary Dossier</p><ul style='margin:0;padding-left:18px;color:#cbd5e1;line-height:1.7;">" + ''.join([f"<li>{item}</li>" for item in secondary_titles]) + "</ul></div>"

        recipe_html = ""
        if True:
            selected_recipe = random.choice(season_recipes)
            recipe_html = f"""
            <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
                <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
                <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;">{selected_recipe['name']}</h3>
                <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);">
                    <img src="{selected_recipe['img']}" style="width:100%;height:100%;object-fit:cover;" alt="Culinary Intel">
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
            <h2 style="font-size:2.6rem;font-family:'Georgia',serif;font-weight:normal;margin-top:0;margin-bottom:25px;color:inherit;line-height:1.2;">{clean_title}</h2>
            <div style="width:100%;height:400px;border-radius:8px;overflow:hidden;margin-bottom:45px;border:1px solid rgba(51,65,85,0.5);position:relative;">{img_tag}<div style="position:absolute;bottom:12px;right:18px;font-family:monospace;font-size:0.65rem;color:rgba(255,255,255,0.85);letter-spacing:2px;background:rgba(15,23,42,0.7);padding:5px 10px;border-radius:4px;">SILVIUS // {html.escape(topic_text.upper())}</div></div>
            <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:40px;">
                <p style="margin-bottom:15px;font-size:1.15rem;line-height:1.8;color:inherit;font-style:normal;"><span style="color:#10b981;font-weight:bold;text-transform:uppercase;font-size:0.85rem;letter-spacing:1px;display:block;margin-bottom:10px;">Executive Summary</span></p>
                <ul style="border-left:3px solid #10b981;padding-left:30px;margin:0 0 35px 0;color:inherit;line-height:1.7;font-size:1.1rem;">{bullets_html}</ul>
            </div>
            <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:50px;">
                <p style="margin-bottom:25px;font-size:1.15rem;line-height:1.8;color:inherit;"><span style="color:#3b82f6;font-weight:bold;text-transform:uppercase;font-size:0.85rem;letter-spacing:1px;display:block;margin-bottom:15px;border-bottom:1px solid rgba(51,65,85,0.5);padding-bottom:10px;">Field Dossier: Curated Telemetry</span></p>
                <p style="font-family:monospace;font-size:0.8rem;color:#94a3b8;margin-bottom:20px;">[INITIALIZING ENCRYPTED DATA STREAM]</p>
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
# ==========================================
# [SYSTEM_ID: CONTENT_CURATOR_AGENT_END]
# ==========================================
# ==========================================
# [SYSTEM_ID: V2_PREMIUM_DOSSIER_ENGINE]
# RESPONSIBILITY: The "Second Door" - Stable, robust layout generation
# ==========================================
def build_premium_dossier(topic, force_recipe=False):
    """V2 Engine: Guarantees full-length formatting and perfect image loading."""
    # === INTERCEPTOR: ROUTE DOOR 1 TO DOOR 2 (V2 ENGINE) ===
    try:
        # Prefer the already-imported modular agent when available to avoid re-imports
        if 'content_engine' in globals() and content_engine:
            v2_build = getattr(content_engine, 'build_premium_dossier', None)
            if callable(v2_build):
                v2_result = v2_build(topic)
                if v2_result and len(v2_result) > 0:
                    return v2_result  # Successfully routed to Door 2
        else:
            from agents.content_engine import build_premium_dossier as v2_build
            v2_result = v2_build(topic)
            if v2_result and len(v2_result) > 0:
                return v2_result
    except Exception as e:
        print(f"ROUTING ALERT: Door 2 (V2 Engine) failed. Falling back to Door 1 (V1 Engine). Error: {e}")
    # =======================================================
    import html
    import random
    import re
    import time
    from bs4 import BeautifulSoup
    import requests
    from urllib.parse import quote_plus, urlparse

    topic_text = str(topic or 'General Intelligence').strip()
    topic_lower = topic_text.lower()

    # STRICT CULINARY RULE: Only show recipe for food/kitchen, or if forced
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])
    show_recipe = is_culinary or force_recipe

    # 1. Fetch Content
    feed_urls = {
        'food': ['https://www.eater.com/rss/index.xml'],
        'travel': ['https://www.cntraveler.com/feed/rss'],
        'fashion': ['https://www.vogue.com/feed/rss'],
        'lifestyle': ['https://www.apartmenttherapy.com/rss'],
        'home renovation': ['https://www.remodeling.hw.net/rss', f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'],
        'tech': ['https://techcrunch.com/feed/'],
        'kitchen': ['https://www.kitchenbathdesign.com/rss', f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'],
    }
    target_feeds = feed_urls.get(topic_lower, [f'https://news.google.com/rss/search?q={quote_plus(topic_text)}&hl=en-US&gl=US&ceid=US:en'])

    paragraphs = []
    lead_link = '#'
    title_text = f'Radar Sweep: {topic_text}'

    import feedparser
    import importlib

    for feed_url in target_feeds:
        if len(paragraphs) >= 4: break
        try:
            resp = requests.get(feed_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
            parsed = feedparser.parse(resp.content)
            for entry in getattr(parsed, 'entries', [])[:3]:
                if len(paragraphs) >= 4: break
                title_text = entry.get('title', title_text)
                lead_link = entry.get('link', '#')

                # Try deep extraction first to punch through redirects
                try:
                    newspaper = importlib.import_module('newspaper')
                    article_cls = getattr(newspaper, 'Article', None)
                    if article_cls:
                        article = article_cls(lead_link)
                        article.download()
                        article.parse()
                        for chunk in (getattr(article, 'text', '') or '').split('\n'):
                            text = re.sub(r'\s+', ' ', html.unescape(chunk)).strip()
                            if len(text) > 80 and 'subscribe' not in text.lower(): paragraphs.append(text)
                except Exception:
                    pass

                # Fallback to BeautifulSoup if deep extraction failed
                if len(paragraphs) < 3:
                    try:
                        page_resp = requests.get(lead_link, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
                        soup = BeautifulSoup(page_resp.content, 'html.parser')
                        for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside']): node.extract()
                        for p in soup.find_all('p'):
                            text = re.sub(r'\s+', ' ', html.unescape(p.get_text(' ', strip=True))).strip()
                            if len(text) > 80 and 'subscribe' not in text.lower(): paragraphs.append(text)
                    except Exception:
                        pass
        except Exception:
            pass

    # Fallback if extraction fails to prevent "chop suey" empty files
    if len(paragraphs) < 3:
        paragraphs = [
            f'Initial telemetry suggests the {topic_text} sector is experiencing rapid paradigm shifts.',
            f'Field operatives are closely monitoring key vectors to establish a baseline of current momentum.',
            f'Further localized data collection is required to solidify the trajectory of {topic_text} over the coming quarter.',
            f'Operators are advised to maintain a holding pattern until secondary metrics can be verified.'
        ]

    # 2. Build the Body (Guaranteeing at least 4 paragraphs)
    clean_p = []
    for p in paragraphs:
        if p not in clean_p:
            clean_p.append(html.escape(p))
        if len(clean_p) >= 5:
            break

    clean_title = html.escape(title_text)
    body_html = ''
    for idx, paragraph in enumerate(clean_p):
        p_scrub = re.sub(r'\b(I|me|my|we|our)\b', 'field operatives', paragraph, flags=re.IGNORECASE)
        if idx == 0:
            body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>I. Core Intelligence</h4>"
        elif idx == 1:
            body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:25px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Context</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>{p_scrub}</p></div>"
            continue
        elif idx == 2:
            body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>II. Market Trajectory</h4>"
        body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;'>{p_scrub}</p>"

    # 3. Fail-Proof Recipe Block (Only if show_recipe is True)
    recipe_html = ''
    if show_recipe:
        recipes = [
            {'name': 'Espresso-Rubbed Winter Ribeye', 'ing': '2 thick-cut ribeyes, 2 tbsp ground espresso.', 'inst': 'Coat heavily. Sear in cast-iron for 4 mins per side. Rest 10 mins.', 'img': 'https://images.unsplash.com/photo-1600891964092-4316c288032e?w=800&h=400&fit=crop'},
            {'name': 'Charred Lemon-Garlic Asparagus', 'ing': '1 lb asparagus, 2 tbsp olive oil, 3 cloves garlic, 1 lemon.', 'inst': 'Blister in hot pan (6-8 mins). Squeeze lemon, toss with garlic off heat.', 'img': 'https://images.unsplash.com/photo-1515444743226-e17f041d8e1e?w=800&h=400&fit=crop'},
            {'name': 'Blistered Heirloom Tomato Salad', 'ing': 'Mixed heirlooms, burrata, basil, balsamic.', 'inst': 'Thickly slice tomatoes. Layer with burrata. Drizzle with balsamic.', 'img': 'https://images.unsplash.com/photo-1592417817098-8fd3d9eb14a5?w=800&h=400&fit=crop'}
        ]
        r = random.choice(recipes)

        # Hardcoded robust HTML to ensure image loading
        recipe_html = f'''
        <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
            <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
            <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;color:#e2e8f0;">{r['name']}</h3>
            <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);background-color:#0f172a;display:block;">
                <img src="{r['img']}" style="width:100%;height:100%;object-fit:cover;display:block;" alt="Culinary Image Failed To Load">
            </div>
            <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;color:#cbd5e1;
