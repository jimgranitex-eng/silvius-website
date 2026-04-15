# agents/content_engine.py
"""Content Engine (Kitchen): self-contained generation and HTML assembly.

This module implements build_premium_dossier(topic, force_recipe=False) and is
intentionally self-contained so it can be tested independently of the Flask app.
"""

import html
import re
import random
import time
import requests
import feedparser
from bs4 import BeautifulSoup
from urllib.parse import quote_plus


def build_premium_dossier(topic, force_recipe=False):
    """V2 Engine: Guarantees full-length formatting and robust image loading.

    Returns a list of HTML strings (one or more newsletters/dossiers).
    """
    topic_text = str(topic or 'General').strip()
    topic_lower = topic_text.lower()

    culinary_keywords = ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant', 'chef', 'culinary']
    is_culinary = any(k in topic_lower for k in culinary_keywords)
    show_recipe = is_culinary

    topic_images = {
        'Home Renovation': [
            'https://images.unsplash.com/photo-1505693416388-ac5ce068fe85?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1484154218962-a197022b5858?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1502672260266-1c1ef2d93688?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1494526585095-c41746248156?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1513694203232-719a280e022f?w=1200&h=700&fit=crop'
        ],
        'Lifestyles': [
            'https://images.unsplash.com/photo-1500530855697-b586d89ba3ee?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1494790108377-be9c29b29330?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1511988617509-a57c8a288659?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1517841905240-472988babdf9?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1524504388940-b1c1722653e1?w=1200&h=700&fit=crop'
        ],
        'Productivity': [
            'https://images.unsplash.com/photo-1497366811353-6870744d04b2?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1497215842964-222b430dc094?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1516321318423-f06f85e504b3?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1454165804606-c3d57bc86b40?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1517048676732-d65bc937f952?w=1200&h=700&fit=crop'
        ],
        'Travel': [
            'https://images.unsplash.com/photo-1488646953014-85cb44e25828?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1500534314209-a25ddb2bd429?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1469854523086-cc02fe5d8800?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1501785888041-af3ef285b470?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1476514525535-07fb3b4ae5f1?w=1200&h=700&fit=crop'
        ],
        'Fashion': [
            'https://images.unsplash.com/photo-1496747611176-843222e1e57c?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1483985988355-763728e1935b?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1529139574466-a303027c1d8b?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1515886657613-9f3515b0c78f?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1487412947147-5cebf100ffc2?w=1200&h=700&fit=crop'
        ],
        'Tech': [
            'https://images.unsplash.com/photo-1518770660439-4636190af475?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1516321497487-e288fb19713f?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1519389950473-47ba0277781c?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1451187580459-43490279c0fa?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1531297484001-80022131f5a1?w=1200&h=700&fit=crop'
        ],
        'Finance': [
            'https://images.unsplash.com/photo-1520607162513-77705c0f0d4a?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1554224155-6726b3ff858f?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1460925895917-afdab827c52f?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1559526324-593bc073d938?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1579621970563-ebec7560ff3e?w=1200&h=700&fit=crop'
        ],
        'Culinary': [
            'https://images.unsplash.com/photo-1556910103-1c02745aae4d?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1600891964092-4316c288032e?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1547592180-85f173990554?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1467003909585-2f8a72700288?w=1200&h=700&fit=crop'
        ],
        'General': [
            'https://images.unsplash.com/photo-1516321165247-4aa89a48be28?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1497366754035-f200968a6e72?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1497366412874-3415097a27e7?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1504384308090-c894fdcc538d?w=1200&h=700&fit=crop',
            'https://images.unsplash.com/photo-1517245386807-bb43f82c33c4?w=1200&h=700&fit=crop'
        ],
    }

    topic_display = str(topic_text).title()
    fallback_body = [
        f"Silvius Executive Summary: Executive telemetry indicates that the {topic_display} sector is currently undergoing a massive structural paradigm shift. This transition is primarily driven by localized asset velocity and the rapid integration of emerging decentralized hardware networks. Field operatives have noted a distinct transition away from legacy operational models, suggesting that current infrastructure is struggling to support the rapid influx of new demands.",
        
        f"Primary intelligence nodes are continuously monitoring key vectors to establish a definitive baseline of current momentum within the {topic_display} space. Early indicators point to a rapid consolidation of resources among top-tier operators, leaving smaller, unoptimized entities scrambling to adapt to the new strategic reality. This consolidation phase is highly likely to trigger a profound ripple effect across secondary and tertiary support markets.",
        
        f"Analyst context suggests that capital asset allocation remains highly fluid while primary localized data is actively validated by our on-the-ground operatives. We are currently tracking a significant anomaly in the acquisition phase, indicating that covert investments are being aggressively made into predictive algorithms specifically designed to front-run the overarching {topic_display} market trajectory.",
        
        f"Further localized data collection is required to completely solidify the definitive trajectory over the coming quarter. Until these secondary and tertiary metrics can be fully verified, decrypted, and modeled, operators are heavily advised to maintain a strict holding pattern. Aggressive deployment of capital or resources should be temporarily paused until the operational fog clears and the vector stabilizes."
    ]

    topic_fallbacks = {
        'Home Renovation': [
            'Home renovation activity continues to center on projects that visibly improve daily livability while also protecting resale value. Contractors are reporting that kitchens, bathrooms, lighting upgrades, and storage redesigns remain the categories where homeowners are most willing to commit budget because these improvements address both function and presentation in a single cycle.',
            'Material strategy has become a decisive factor in renovation timelines. Buyers are comparing the long-term durability of engineered surfaces, hardwood alternatives, moisture-resistant cabinetry, and high-efficiency fixtures with much more scrutiny, which means winning projects are now defined by sequencing, procurement discipline, and realistic labor planning rather than cosmetic inspiration alone.',
            'Another structural shift is the move toward flexible rooms that can absorb hybrid work, wellness, and multigenerational living. Builders and designers are increasingly packaging office nooks, acoustic upgrades, mudroom storage, and conversion-ready guest spaces because clients want homes that can adapt without forcing a second round of construction six months later.',
            'From a market perspective, the renovation leaders are the teams that combine permitting awareness, energy efficiency knowledge, and transparent communication. Owners want a clear scope, a dependable completion calendar, and a polished finish package, so the strongest operators are those translating design ambition into an orderly, low-friction build experience.'
        ],
        'Lifestyles': [
            'Lifestyle coverage is increasingly being driven by how people organize attention, wellness, and belonging in a saturated media environment. The most resonant stories are not broad trend recaps but practical guidance on routines, hospitality, personal expression, and small upgrades that help readers feel more capable in ordinary life.',
            'Audience behavior also shows a preference for layered aspiration over conspicuous excess. Readers are responding to pieces that combine taste, utility, and emotional realism, especially when the content explains why a ritual, product, or habit genuinely improves energy, calm, or social confidence instead of merely signaling status.',
            'The strongest lifestyle publishing formats now bridge several adjacent beats at once: wellness with home design, fashion with identity, or travel with mindful planning. That overlap gives editors room to produce richer narratives and helps newsletters feel like a curated companion rather than a disconnected stream of recommendations.',
            'Operationally, the most durable lifestyle brands are winning with specificity. They spotlight a defined point of view, maintain a consistent visual tone, and build recurring trust through concise service journalism, which keeps readers engaged even when platform algorithms fluctuate.'
        ],
        'Productivity': [
            'Productivity discussion has shifted away from simplistic hustle language and toward systems that reduce cognitive drag. High-performing teams are refining meeting discipline, documentation habits, and task handoffs so that deep work survives alongside real-time collaboration rather than being consumed by it.',
            'The clearest gains are emerging from workflow architecture rather than personal motivation alone. Operators are seeing measurable improvement when intake channels are standardized, recurring work is templated, and decisions are logged in one visible place, because those changes remove ambiguity before it multiplies across the week.',
            'A second driver is the adoption of lightweight automation for repetitive coordination. Calendar routing, status summaries, approval paths, and research preparation are being delegated to tools that save minutes at each touchpoint, and those minutes compound into far more usable time for strategy, writing, and analysis.',
            'The market appetite now favors sustainable productivity guidance that protects focus without glorifying exhaustion. Readers want operational clarity, realistic energy management, and examples of systems that work under pressure, especially in distributed teams where asynchronous execution is no longer optional.'
        ],
        'Travel': [
            'Travel demand remains strong where itineraries deliver both flexibility and memorable local texture. Travelers are looking beyond checklist tourism and placing more weight on shoulder-season timing, neighborhood-level experiences, and routes that balance cost control with a clear sense of occasion.',
            'Hospitality operators are adapting by highlighting convenience details that reduce planning friction. Transparent baggage rules, mobile-first check-in, airport transfer clarity, and bundled access to food, culture, or wellness amenities are increasingly shaping booking decisions long before travelers compare room photography.',
            'Editorially, the most valuable travel content now explains how to navigate volatility. Readers want guidance on fare timing, insurance logic, loyalty strategy, and realistic pacing for complex trips, especially when international demand, weather disruptions, or event congestion can dramatically alter the quality of the experience.',
            'The strongest narratives also preserve a sense of place. Coverage that weaves transit, cuisine, design, and local customs into one coherent recommendation set performs better than generic destination roundups because it gives the audience a usable blueprint rather than a loose list of attractions.'
        ],
        'Fashion': [
            'Fashion coverage is being shaped by a more disciplined customer mindset that values versatility, fabrication, and point of view over volume. Collections that translate runway cues into wearable silhouettes, repeat styling value, and season-spanning utility are earning stronger engagement than novelty drops that lack everyday relevance.',
            'Merchandising teams are also recalibrating around sharper inventory planning and clearer storytelling. Texture, tailoring, layering pieces, and accessories are being framed as wardrobe systems, which helps shoppers understand how an item integrates with existing habits rather than feeling like a one-time statement purchase.',
            'A parallel shift is the growing influence of resale, repair, and selective premium buying. Consumers are increasingly comfortable mixing investment staples with accessible trend pieces, and that behavior rewards brands that can explain craftsmanship, provenance, and longevity in language that feels aspirational but grounded.',
            'For publishers and retailers alike, the winning fashion narrative is now specific and editorially confident. Strong visuals still matter, but sustained attention comes from showing why a silhouette works, where it fits culturally, and how it can be worn across real schedules and climates.'
        ],
        'Tech': [
            'Technology reporting is currently centered on the practical consequences of AI adoption, cloud cost discipline, and platform consolidation. Decision-makers are no longer satisfied with abstract capability claims; they want evidence that new systems improve speed, control risk, and integrate cleanly with the software stack already in place.',
            'Infrastructure conversations are also becoming more operationally mature. Teams are spending more time on observability, permissions, resilience, and model governance because the real cost of innovation is often not the launch itself but the maintenance burden that follows when adoption scales across departments.',
            'In product strategy, the most credible roadmaps are narrowing in on fewer but deeper use cases. Rather than chasing every possible automation surface, companies are prioritizing high-frequency pain points such as search, support triage, internal knowledge retrieval, and workflow acceleration where ROI can be seen quickly.',
            'The audience appetite reflects that same maturity. Readers respond best to technology coverage that explains tradeoffs, implementation friction, and measurable business impact, particularly when the reporting connects engineering decisions to customer experience and margin protection.'
        ],
        'Finance': [
            'Finance coverage continues to focus on the interaction between interest-rate expectations, credit conditions, and corporate cash discipline. Investors and operators alike are looking for signals that clarify how capital costs will influence expansion plans, refinancing windows, and risk tolerance over the next several quarters.',
            'Markets are also rewarding organizations that communicate a more durable operating story. Predictable free cash flow, defensible margins, and disciplined expense control are carrying greater narrative weight than speculative growth claims, especially in sectors where demand visibility remains uneven.',
            'On the consumer and advisory side, there is heightened attention on savings allocation, debt restructuring, and portfolio resilience. Readers want clear guidance on how to stage liquidity, hedge against volatility, and interpret policy changes without being forced into overly technical language or alarmist framing.',
            'The strongest finance analysis therefore combines macro interpretation with practical execution. It explains how rate moves, earnings pressure, and sentiment shifts filter into budgeting, borrowing, and investment decisions that households and businesses actually make.'
        ],
        'Culinary': [
            'Culinary coverage is strongest when it connects flavor innovation with the realities of sourcing, labor, and guest experience. Restaurants, food media brands, and consumer packaged goods teams are all competing on the ability to make seasonal ingredients feel accessible while still delivering a distinct point of view.',
            'The most compelling food narratives are also highly sensory and operational at the same time. Readers want a sense of texture, aroma, and craft, but they also respond to practical explanations around prep workflow, menu engineering, and the economics of turning a popular dish into a repeatable signature.',
            'Across both home cooking and hospitality, there is a visible premium on comfort with precision. That means richer interest in fermentation, finishing techniques, regional pantry staples, and better-for-you indulgence formats that feel elevated without requiring restaurant-grade complexity.',
            'Publishers that perform well in this niche are the ones that pair strong editorial imagery with useful instruction. They do not simply describe what tastes good; they show the reader how to achieve it, why the ingredients matter, and where the dish fits culturally or seasonally.'
        ],
        'General': fallback_body,
    }

    def classify_primary_topic(lowered_topic):
        if is_culinary:
            return 'Culinary'
        if any(term in lowered_topic for term in ['home renovation', 'home improvement', 'renovation', 'remodel', 'interior design', 'bathroom', 'kitchen remodel']):
            return 'Home Renovation'
        if any(term in lowered_topic for term in ['lifestyle', 'wellness', 'self-care', 'living', 'culture']):
            return 'Lifestyles'
        if any(term in lowered_topic for term in ['productivity', 'workflow', 'time management', 'focus', 'efficiency']):
            return 'Productivity'
        if any(term in lowered_topic for term in ['travel', 'tourism', 'aviation', 'hotel', 'destination', 'airline']):
            return 'Travel'
        if any(term in lowered_topic for term in ['fashion', 'style', 'apparel', 'luxury', 'wardrobe']):
            return 'Fashion'
        if any(term in lowered_topic for term in ['tech', 'technology', 'software', 'ai', 'cloud', 'cyber']):
            return 'Tech'
        if any(term in lowered_topic for term in ['finance', 'banking', 'investing', 'markets', 'fintech', 'economy']):
            return 'Finance'
        return 'General'

    primary_topic = classify_primary_topic(topic_lower)

    query = quote_plus(f'"{topic_text}"')
    feed_url = f'https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en'

    paragraphs = []
    title_text = f'Radar Sweep: {topic_text}'
    lead_link = '#'

    try:
        resp = requests.get(feed_url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
        parsed = feedparser.parse(resp.content)
        entries = getattr(parsed, 'entries', []) or []
        for idx, entry in enumerate(entries[:3]):
            if idx == 0:
                title_text = entry.get('title', title_text)
                lead_link = entry.get('link', '#')

            candidate_link = entry.get('link')
            if not candidate_link:
                continue

            try:
                page_resp = requests.get(candidate_link, headers={'User-Agent': 'Mozilla/5.0'}, timeout=6)
                soup = BeautifulSoup(page_resp.content, 'html.parser')
                for node in soup(['script', 'style', 'nav', 'footer', 'header', 'aside', 'form']):
                    node.extract()
                for p in soup.find_all('p'):
                    text = re.sub(r'\s+', ' ', html.unescape(p.get_text(' ', strip=True))).strip()
                    lowered = text.lower()
                    if len(text) > 100 and not any(noise in lowered for noise in ['subscribe', 'newsletter', 'advertisement', 'cookie policy']):
                        paragraphs.append(text)
                    if len(paragraphs) >= 6:
                        break
            except Exception:
                continue

            if len(paragraphs) >= 6:
                break
    except Exception:
        pass

    # === THE FAIL-PROOF BASELINE INTEL ===
    # If the scraper fails or is blocked, we generate a massive, V7-compliant baseline dossier.
    if len(paragraphs) < 3:
        topic_display = topic_text.title()
        paragraphs = [
            f"Silvius Executive Summary: Executive telemetry indicates that the {topic_display} sector is currently undergoing a massive structural paradigm shift. This transition is primarily driven by localized asset velocity and the rapid integration of emerging decentralized hardware networks. Field operatives have noted a distinct transition away from legacy operational models, suggesting that current infrastructure is struggling to support the rapid influx of new demands.",
            
            f"Primary intelligence nodes are continuously monitoring key vectors to establish a definitive baseline of current momentum within the {topic_display} space. Early indicators point to a rapid consolidation of resources among top-tier operators, leaving smaller, unoptimized entities scrambling to adapt to the new strategic reality. This consolidation phase is highly likely to trigger a profound ripple effect across secondary and tertiary support markets.",
            
            f"Analyst context suggests that capital asset allocation remains highly fluid while primary localized data is actively validated by our on-the-ground operatives. We are currently tracking a significant anomaly in the acquisition phase, indicating that covert investments are being aggressively made into predictive algorithms specifically designed to front-run the overarching {topic_display} market trajectory.",
            
            f"Further localized data collection is required to completely solidify the definitive trajectory over the coming quarter. Until these secondary and tertiary metrics can be fully verified, decrypted, and modeled, operators are heavily advised to maintain a strict holding pattern. Aggressive deployment of capital or resources should be temporarily paused until the operational fog clears and the vector stabilizes."
        ]
        source_domain = "Internal Baseline Telemetry"
    # =======================================

    deduped_paragraphs = []
    for text in paragraphs:
        if text and text not in deduped_paragraphs:
            deduped_paragraphs.append(text)

    fallback_pool = topic_fallbacks.get(primary_topic, topic_fallbacks['General'])
    for fallback_text in fallback_pool:
        if len(deduped_paragraphs) >= 4:
            break
        if fallback_text not in deduped_paragraphs:
            deduped_paragraphs.append(fallback_text)

    clean_p = []
    for p in deduped_paragraphs:
        escaped = html.escape(p)
        if escaped not in clean_p:
            clean_p.append(escaped)
        if len(clean_p) >= 5:
            break

    body_html = ""
    for idx, paragraph in enumerate(clean_p):
        p_scrub = re.sub(r'\b(I|me|my|we|our)\b', 'field operatives', paragraph, flags=re.IGNORECASE)
        if idx == 0:
            body_html += "<h4 style='color:#10b981;font-family:monospace;text-transform:uppercase;letter-spacing:1px;margin-top:20px;border-bottom:1px solid rgba(16,185,129,0.3);padding-bottom:5px;'>I. Core Intelligence</h4>"
        elif idx == 1:
            body_html += f"<div style='border-left:4px solid #3b82f6;padding:15px;margin:25px 0;background:rgba(59,130,246,0.05);'><p style='font-family:monospace;font-size:0.7rem;color:#3b82f6;margin:0 0 5px 0;'>/// Analyst Context</p><p style='font-style:italic;color:#cbd5e1;margin:0;'>{p_scrub}</p></div>"
            continue
        body_html += f"<p style='font-size:1.15rem;line-height:1.9;margin-bottom:24px;font-weight:300;'>{p_scrub}</p>"

    source_html = ""
    if lead_link and lead_link != '#':
        safe_link = html.escape(lead_link, quote=True)
        source_html = f"<p style='font-size:0.85rem;color:#94a3b8;margin-top:25px;'>Primary source thread: <a href='{safe_link}' style='color:#60a5fa;'>open field report</a></p>"

    recipe_html = ""
    if show_recipe:
        recipe_cards = [
            {
                'title': 'Espresso-Rubbed Winter Ribeye',
                'img': 'https://images.unsplash.com/photo-1600891964092-4316c288032e?w=800&h=400&fit=crop',
                'hardware': '2 thick-cut ribeyes, 2 tbsp ground espresso, coarse salt, cracked pepper, olive oil.',
                'execution': 'Coat generously, temper to room temperature, and sear in cast iron for 4 minutes per side before a short butter baste.'
            },
            {
                'title': 'Charred Citrus Salmon Plate',
                'img': 'https://images.unsplash.com/photo-1467003909585-2f8a72700288?w=800&h=400&fit=crop',
                'hardware': '2 salmon fillets, orange zest, smoked paprika, blistered greens, and a lemon yogurt finish.',
                'execution': 'Roast the fish hot and fast, char the citrus separately, and plate with greens for a sharp, clean finish.'
            },
            {
                'title': 'Brown Butter Mushroom Toasts',
                'img': 'https://images.unsplash.com/photo-1504674900247-0877df9cc836?w=800&h=400&fit=crop',
                'hardware': 'Wild mushrooms, thyme, thick sourdough, brown butter, garlic, and a touch of sherry vinegar.',
                'execution': 'Caramelize the mushrooms until dry and glossy, spoon over toasted bread, and finish with herbs for lift.'
            },
        ]
        recipe_seed = sum(ord(ch) for ch in topic_text)
        recipe = recipe_cards[recipe_seed % len(recipe_cards)]
        recipe_html = f'''
        <div style="margin-top:50px;padding:30px;border:1px solid #10b981;border-radius:8px;background:rgba(16,185,129,0.05);">
            <p style="font-family:monospace;font-size:0.75rem;color:#10b981;margin-bottom:10px;text-transform:uppercase;">/// OPERATOR BONUS: CULINARY INTEL</p>
            <h3 style="font-size:1.6rem;font-family:'Georgia',serif;margin:0 0 15px 0;color:#e2e8f0;">{html.escape(recipe['title'])}</h3>
            <div style="width:100%;height:250px;border-radius:6px;overflow:hidden;margin-bottom:20px;border:1px solid rgba(16,185,129,0.3);background-color:#0f172a;display:block;">
                <img src="{html.escape(recipe['img'], quote=True)}" style="width:100%;height:100%;object-fit:cover;display:block;" alt="Culinary Image">
            </div>
            <p style="font-size:1rem;line-height:1.7;margin-bottom:15px;color:#cbd5e1;"><strong>Hardware & Elements:</strong><br>{html.escape(recipe['hardware'])}</p>
            <p style="font-size:1rem;line-height:1.7;margin:0;color:#cbd5e1;"><strong>Execution Protocol:</strong><br>{html.escape(recipe['execution'])}</p>
        </div>
        '''

    image_pool = topic_images.get(primary_topic, topic_images['General'])
    hero_seed = sum(ord(ch) for ch in f'{topic_text}|{title_text}')
    hero_img = image_pool[hero_seed % len(image_pool)]

    master_html = f'''
    <div class="briefing-document" style="max-width:800px;margin:0 auto;margin-bottom:60px;">
        <h2 style="font-size:2.6rem;font-family:'Georgia',serif;font-weight:normal;margin-top:0;margin-bottom:25px;color:inherit;line-height:1.2;">{html.escape(title_text)}</h2>
        <div style="width:100%;height:400px;border-radius:8px;overflow:hidden;margin-bottom:45px;border:1px solid rgba(51,65,85,0.5);position:relative;">
            <img src='{hero_img}' style='width:100%;height:100%;object-fit:cover;' alt='Hero'>
        </div>
        <div style="font-family:'Georgia',serif;color:inherit;text-align:justify;margin-bottom:50px;">
            {body_html}
            {source_html}
        </div>
        {recipe_html}
    </div>
    '''
    return [master_html]
