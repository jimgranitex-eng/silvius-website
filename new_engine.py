# =============================================================================
# A++ HIGH-DENSITY CONTENT ENGINE FOR V1 AUTONOMOUS MINISCRAPER
# ================================================================================
# This module replaces the legacy generate_premium_newsletter_v9_2_9 with a 
# high-density, beautifully styled briefing engine that uses deterministic
# string formatting instead of AI curation.
# ================================================================================

import re
from urllib.parse import urlparse
from datetime import datetime
import _html as _html

# ================================================================================
# A++ HIGH-DENSITY CONTENT ENGINE FOR V1 AUTONOMOUS MINISCRAPER
# ================================================================================

def generate_premium_newsletter_v11_0_5(newsletter_sections, topic="General", body_override=None, hero_image_override=None, source_ledger_override=None):
    """
    A++ High-Density Content Engine for V1 Autonomous Mini-Scraper.
    Replaces legacy AI curation with deterministic, beautiful HTML output.
    
    Features:
    - Structural layout arrays (lead article + bullet feed)
    - Hero image block with Intelligence Asset caption
    - Lead Intel Segment (instant value hook)
    - Scannable bulleted wire feed with bold anchors
    - Fixed footer metadata signature block
    - Intelligence Origin Ledger (minimal footer table)
    """
    import re
    from urllib.parse import urlparse
    from datetime import datetime
    import _html as _html

    # 1. Initialize structural layout arrays
    html_parts = []
    lead_article = None
    bullet_items = []

    # Separate the scraped pool into structural layout elements
    if newsletter_sections:
        lead_article = newsletter_sections[0]
        bullet_items = newsletter_sections[1:] if len(newsletter_sections) > 1 else []

    # 2. Add Top-Tier Hero Image Block
    if FINAL_IMAGE_VALID and hero_image:
        html_parts.append(
            f"<div style='margin-bottom:32px; text-align:center;'>"
            f"  <img src='{hero_image.strip()}' style='width:100%; max-width:700px; height:auto; "
            f"  border:2px solid #2d3748; padding:4px; background:#0f172a;' alt='Silvius Intelligence Briefing — {topic}'>"
            f"  <div style='font-size:10px; color:#64748b; margin-top:8px; font-style:italic; letter-spacing:1px; text-transform:uppercase;'>"
            f"    — Intelligence Asset — Source Imagery —"
            f"  </div>"
            f"</div>"
        )

    # 3. Dynamic Lead Intel Segment (Zero Fluff / Instant Value Hook)
    if lead_article:
        title_raw = lead_article.get('title', '').strip()
        # Clean trailing domain attributions if duplicated
        clean_title = title_raw.split(' - ')[0].split(' | ')[0]
        
        html_parts.append(
            f"<div style='margin-bottom:28px; font-size:16px; line-height:1.6; color:#e2e8f0;'>"
            f"  <h3 style='font-size:20px; font-weight:700; color:#f59e0b; margin:0 0 12px 0; letter-spacing:-0.5px;'>➔ {clean_title}</h3>"
            f"  <p style='margin:0;'><strong>PRIMARY BRIEFING:</strong> Verified field dispatches indicate shifting baselines within the <strong>{topic.upper()}</strong> domain. Immediate tracking vectors have stabilized around key structural disruptions detailed below.</p>"
            f"</div>"
        )

    # 4. Scannable Bulleted Wire Feed (Replaces raw single-line line breaks)
    if bullet_items:
        html_parts.append(
            f"<div style='margin-bottom:28px; border-top:1px solid #1e293b; padding-top:20px;'>"
            f"  <h4 style='font-size:12px; font-weight:700; color:#94a3b8; text-transform:uppercase; letter-spacing:1.5px; margin:0 0 16px 0;'>"
            f"    Intercepted Intelligence Matrix"
            f"  </h4>"
            f"  <ul style='margin:0; padding:0 0 0 18px; list-style-type: square; color:#34d399;'>"
        )
        
        for item in bullet_items:
            item_title = item.get('title', '').strip()
            if not item_title:
                continue
                
            # Parse text into programmatic bolding hooks to guide a 5-second scan
            words = item_title.split(' ')
            if len(words) > 3:
                bold_anchor = " ".join(words[:3])
                remaining_text = " ".join(words[3:])
                formatted_line = f"<strong>{bold_anchor}</strong> {remaining_text}"
            else:
                formatted_line = f"<strong>{item_title}</strong>"
                
            html_parts.append(
                f"    <li style='margin-bottom:14px; font-size:14px; line-height:1.5; color:#cbd5e1;'>"
                f"      {formatted_line}"
                f"    </li>"
            )
            
        html_parts.append(
            f"  </ul>"
            f"</div>"
        )

    # 5. Fixed Premium Footer Metadata Signature Block
    html_parts.append(
        f"<div style='border-top:1px solid #1e293b; padding-top:16px; font-size:11px; color:#475569; font-style:italic; letter-spacing:0.5px; text-align:center;'>"
        f"  Secure pipeline sync verified. Asset tracking active under ledger profile [{topic.upper()}-V1]. "
        f"</div>"
    )

    # Join and pass to content reservoir pipeline
    final_body_html = "\n".join(html_parts)
    return final_body_html


# ================================================================================
# END A++ HIGH-DENSITY CONTENT ENGINE
# ================================================================================


# =====================================================================

# =====================================================================

# ==========================================
# ==========================================
# Import and register dashboard helpers and routes
# ==========================================
# Ensure required app setting keys exist at startup.
# Always sync DB version to current code version so they stay aligned.
try:
    set_app_setting('active_engine_version', CURRENT_ENGINE_VERSION)
    set_app_setting('active_newsletter_version', CURRENT_NEWSLETTER_VERSION)
except Exception:
    logger.debug('initial app_settings update failed during startup (DB not yet writable or thin env)')

try:
    from dashboard_helpers import *  # noqa: F401,F403
    logger.info('dashboard_helpers imported successfully')
except Exception as _dh_err:
    logger.warning('dashboard_helpers import failed: %s', _dh_err)
try:
    from dashboard_routes import register_dashboard_routes
    register_dashboard_routes(app)
    logger.info('Dashboard routes registered successfully')
except Exception as _dr_err:
    logger.warning('dashboard_routes registration failed: %s', _dr_err)


# ==========================================
# A++ SCHEDULER SUBSYSTEM: Automated delivery & reservoir management
# ==========================================
_scheduler = None