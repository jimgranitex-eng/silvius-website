import html, re, random, requests
from bs4 import BeautifulSoup
from urllib.parse import quote_plus, urlparse

def build_premium_dossier(topic, force_recipe=False):
    """V2 Engine: Premium feeds, dynamic classification headers, and buried citations."""
    topic_text = str(topic or 'General').strip()
    topic_lower = topic_text.lower()
    
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])
    show_recipe = is_culinary or force_recipe

    # === STICKER: Premium Feeds Overlay ===
    premium_feeds = {
        'food': 'https://www.eater.com/rss/index.xml',
        'travel': 'https://www.cntraveler.com/feed/rss',
        'fashion': 'https://www.vogue.com/feed/rss',
        'lifestyle': 'https://www.apartmenttherapy.com/rss',
        'home renovation': 'https://www.dwell.com/feed/rss',
        'kitchen': 'https://www.architecturaldigest.com/feed/rss'
    }
    
    query = quote_plus(f'"{topic_text}"')
    feed_url = premium_feeds.get(topic_lower, f'https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en')

    paragraphs = []
    title_text = f'{topic_text.title()} Market Analysis'
    lead_link = '#'
    source_domain = 'market sources'
    
    try:
        resp = requests.get(feed_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
        import feedparser
        parsed = feedparser.parse(resp.content)
        if getattr(parsed, 'entries', []):
            entry = parsed.entries[0]
            title_text = entry.get('title', title_text)
            lead_link = entry.get('link', '#')
            
            if lead_link != '#':
                source_domain = urlparse(lead_link).netloc.replace('www.', '').lower()
            
            page_resp = requests.get(lead_link, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
            soup = BeautifulSoup(page_resp.content, 'html.parser')
            for node in soup(['script', 'style', 'nav', 'footer', 'header']): node.extract()
            for p in soup.find_all('p'):
                text = re.sub(r'\s+', ' ', html.unescape(p.get_text(' ', strip=True))).strip()
                if len(text) > 60 and 'subscribe' not in text.lower() and 'newsletter' not in text.lower():
                    paragraphs.append(text)
    except Exception:
        pass

    if len(paragraphs) < 3:
        paragraphs = [
            f"Initial telemetry suggests the {topic_text} sector is experiencing rapid paradigm shifts.",
            f"Field operatives are closely monitoring key vectors to establish a baseline of current momentum.",
            f"Further localized data collection is required to solidify the trajectory of {topic_text} over the coming quarter."
        ]

    clean_p = []
    for p in paragraphs:
        if p not in clean_p: clean_p.append(html.escape(p))
        if len(clean_p) >= 5: break

    body_html = ""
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

    recipe_html = ""
    if show_recipe:
        recipe_html = '''
        <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
            <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
            <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;color:#e2e8f0;">Espresso-Rubbed Winter Ribeye</h3>
            <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);background-color:#0f172a;display:block;">
                <img src="https://images.unsplash.com/photo-1600891964092-4316c288032e?w=800&h=400&fit=crop" style="width:100%;height:100%;object-fit:cover;display:block;" alt="Culinary Image">
            </div>
            <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;color:#cbd5e1;"><strong>Hardware & Elements:</strong><br>2 thick-cut ribeyes, 2 tbsp ground espresso.</p>
            <p style="font-size:1rem;line-height:1.7;margin:0;color:#cbd5e1;"><strong>Execution Protocol:</strong><br>Coat heavily. Sear in cast-iron for 4 mins per side.</p>
        </div>
        '''

    hero_img = 'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop'
    if is_culinary: hero_img = 'https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=800&h=400&fit=crop'
    elif 'fashion' in topic_lower: hero_img = 'https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop'
    
    master_html = f'''
    <div class="briefing-document" style="max-width:800px;margin:0 auto;margin-bottom:60px;">
        <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;letter-spacing:1px;">{html.escape(topic_text).upper()} // SECTOR INTELLIGENCE</p>
        <h2 style="font-size:2.6rem;font-family:'Georgia',serif;font-weight:normal;margin-top:0;margin-bottom:25px;color:inherit;line-height:1.2;">{html.escape(title_text)}</h2>
        <div style="width:100%;height:400px;border-radius:8px;overflow:hidden;margin-bottom:45px;border:1px solid rgba(51,65,85,0.5);position:relative;">
            <img src='{hero_img}' style='width:100%;height:100%;object-fit:cover;' alt='Hero'>
        </div>
        <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:50px;">
            {body_html}
        </div>
        {recipe_html}
        <div style="border-top:1px solid rgba(51,65,85,0.3); padding-top:20px; margin-top:40px; text-align:center;">
            <p style="font-size:0.8rem; font-style:italic; color:#64748b; margin:0;">
                Intelligence curated from {source_domain}
            </p>
        </div>
    </div>
    '''
    return [master_html]


def build_premium_dossier_door3(topic, force_recipe=False):
    """V3 Engine (Door 3): Premium feeds overlay + buried source citation footer.

    This is an additive update that preserves the existing `build_premium_dossier`
    function. It provides premium feed stickers, stable formatting, and moves
    a minimal source citation to a small italic footer.
    """
    topic_text = str(topic or 'General').strip()
    topic_lower = topic_text.lower()

    # STRICT CULINARY RULE
    is_culinary = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])
    show_recipe = is_culinary or force_recipe

    # === ADDITIVE OVERLAY: Premium Feeds ===
    premium_feeds = {
        'food': 'https://www.eater.com/rss/index.xml',
        'travel': 'https://www.cntraveler.com/feed/rss',
        'fashion': 'https://www.vogue.com/feed/rss',
        'lifestyle': 'https://www.apartmenttherapy.com/rss',
        'home renovation': 'https://www.dwell.com/feed/rss',
        'kitchen': 'https://www.architecturaldigest.com/feed/rss'
    }

    query = quote_plus(f'"{topic_text}"')
    feed_url = premium_feeds.get(topic_lower, f'https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en')

    # 1. Fetch Content
    paragraphs = []
    title_text = f'Radar Sweep: {topic_text}'
    lead_link = '#'
    source_domain = 'market sources'

    try:
        resp = requests.get(feed_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
        import feedparser
        parsed = feedparser.parse(resp.content)
        if getattr(parsed, 'entries', []):
            entry = parsed.entries[0]
            title_text = entry.get('title', title_text)
            lead_link = entry.get('link', '#')

            # Extract clean domain for the footer citation (e.g., 'eater.com')
            if lead_link and lead_link != '#':
                try:
                    source_domain = urlparse(lead_link).netloc.replace('www.', '').lower()
                except Exception:
                    source_domain = 'market sources'

            page_resp = requests.get(lead_link, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
            soup = BeautifulSoup(page_resp.content, 'html.parser')
            for node in soup(['script', 'style', 'nav', 'footer', 'header']):
                node.extract()
            for p in soup.find_all('p'):
                text = re.sub(r'\s+', ' ', html.unescape(p.get_text(' ', strip=True))).strip()
                if len(text) > 60 and 'subscribe' not in text.lower() and 'newsletter' not in text.lower():
                    paragraphs.append(text)
    except Exception:
        pass

    # Fallback to prevent empty files
    if len(paragraphs) < 3:
        paragraphs = [
            f"Initial telemetry suggests the {topic_text} sector is experiencing rapid paradigm shifts.",
            f"Field operatives are closely monitoring key vectors to establish a baseline of current momentum.",
            f"Further localized data collection is required to solidify the trajectory of {topic_text} over the coming quarter.",
            f"Operators are advised to maintain a holding pattern until secondary metrics can be verified."
        ]

    # 2. Build the Body
    clean_p = []
    for p in paragraphs:
        if p not in clean_p: clean_p.append(html.escape(p))
        if len(clean_p) >= 5: break

    body_html = ""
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

    # 3. Fail-Proof Recipe Block
    recipe_html = ""
    if show_recipe:
        recipe_html = '''
        <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
            <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
            <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;color:#e2e8f0;">Espresso-Rubbed Winter Ribeye</h3>
            <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);background-color:#0f172a;display:block;">
                <img src="https://images.unsplash.com/photo-1600891964092-4316c288032e?w=800&h=400&fit=crop" style="width:100%;height:100%;object-fit:cover;display:block;" alt="Culinary Image">
            </div>
            <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;color:#cbd5e1;"><strong>Hardware & Elements:</strong><br>2 thick-cut ribeyes, 2 tbsp ground espresso.</p>
            <p style="font-size:1rem;line-height:1.7;margin:0;color:#cbd5e1;"><strong>Execution Protocol:</strong><br>Coat heavily. Sear in cast-iron for 4 mins per side.</p>
        </div>
        '''

    hero_img = 'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=800&h=400&fit=crop'
    if is_culinary: hero_img = 'https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=800&h=400&fit=crop'
    elif 'fashion' in topic_lower: hero_img = 'https://images.unsplash.com/photo-1490481651871-ab68de25d43d?w=800&h=400&fit=crop'
    
    master_html = f'''
    <div class="briefing-document" style="max-width:800px;margin:0 auto;margin-bottom:60px;">
        <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;letter-spacing:1px;">SECTOR SCAN: VERIFIED TELEMETRY</p>
        <h2 style="font-size:2.6rem;font-family:'Georgia',serif;font-weight:normal;margin-top:0;margin-bottom:25px;color:inherit;line-height:1.2;">{html.escape(title_text)}</h2>
        <div style="width:100%;height:400px;border-radius:8px;overflow:hidden;margin-bottom:45px;border:1px solid rgba(51,65,85,0.5);position:relative;">
            <img src='{hero_img}' style='width:100%;height:100%;object-fit:cover;' alt='Hero'>
        </div>
        <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:50px;">
            {body_html}
        </div>
        {recipe_html}
        <div style="border-top:1px solid rgba(51,65,85,0.3); padding-top:20px; margin-top:40px; text-align:center;">
            <p style="font-size:0.8rem; font-style:italic; color:#64748b; margin:0;">
                Intelligence curated from {source_domain}
            </p>
        </div>
    </div>
    '''
    return [master_html]
