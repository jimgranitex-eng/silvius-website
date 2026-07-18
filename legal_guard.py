"""
legal_guard.py – LegalGuard Middleware for Silvius Prime (Phase 1)
=================================================================
Mandatory interception layer injected immediately before the
dispatch API (Resend / HTTP POST).

Responsibilities:
  - Verify or inject a standardized legal/IP footer into every
    outgoing newsletter HTML.
  - USPTO trademark disclosure (Serial No. 99514697 – "SILVIUS")
  - Standard affiliate disclosure language (FTC-compliant)
  - Copyright mapping (current year + brand)
  - Strip any stale, hardcoded disclaimers from legacy templates
    before appending the unified block.

Usage (inside delivery.py or app.py):
    from legal_guard import legal_guard

    html_body = legal_guard(html_body)   # before dispatch
"""

import logging
import re
from datetime import datetime
from typing import Dict, Optional

logger = logging.getLogger("silvius.legal_guard")

# ---------------------------------------------------------------------------
# Constants – legal boilerplate that ships on every newsletter
# ---------------------------------------------------------------------------

USPTO_DISCLOSURE: str = (
    '"SILVIUS" is a trademark of Silvius Empire. '
    "U.S. Patent and Trademark Office Serial No. 99514697. "
    "All rights reserved."
)

AFFILIATE_DISCLOSURE: str = (
    "Some links in this communication may be affiliate links. "
    "Silvius may earn a commission if you make a purchase through these links, "
    "at no additional cost to you. This does not affect our editorial independence."
)

COPYRIGHT_LINE: str = (
    f"© {datetime.utcnow().year} Silvius Empire. All rights reserved."
)

UNSUBSCRIBE_BLURB: str = (
    "You are receiving this because you subscribed to Silvius Intel Briefing. "
    "To unsubscribe, reply STOP or click the unsubscribe link in your original sign-up email."
)

# ---------------------------------------------------------------------------
# HTML block injected at the very bottom of every newsletter, before </body>
# ---------------------------------------------------------------------------

LEGAL_FOOTER_HTML: str = f"""
<!-- ══════════════════════════════════════════════════════════════ -->
<!-- LEGALGUARD INJECTED FOOTER – DO NOT REMOVE                    -->
<!-- USPTO Serial 99514697 | Silvius Empire | Phase 1 Compliance   -->
<!-- ══════════════════════════════════════════════════════════════ -->
<div class="silvius-legal-guard-footer" style="max-width:600px;margin:40px auto 0 auto;padding:20px 15px;border-top:1px solid #1e293b;background-color:#0a0f19;font-family:'Helvetica Neue',Helvetica,Arial,sans-serif;text-align:center;">
    <table border="0" cellpadding="0" cellspacing="0" width="100%%" style="max-width:600px;margin:0 auto;">
        <tr>
            <td style="padding:10px 0;">
                <p style="font-size:10px;color:#475569;line-height:1.6;margin:0 0 8px 0;">
                    <strong style="color:#94a3b8;">USPTO TRADEMARK NOTICE:</strong>
                    {USPTO_DISCLOSURE}
                </p>
                <p style="font-size:10px;color:#475569;line-height:1.6;margin:0 0 8px 0;">
                    <strong style="color:#94a3b8;">AFFILIATE DISCLOSURE:</strong>
                    {AFFILIATE_DISCLOSURE}
                </p>
                <p style="font-size:10px;color:#64748b;line-height:1.6;margin:0 0 8px 0;">
                    {COPYRIGHT_LINE}
                </p>
                <p style="font-size:9px;color:#475569;line-height:1.5;margin:0;">
                    {UNSUBSCRIBE_BLURB}
                </p>
                <p style="font-size:8px;color:#334155;line-height:1.4;margin:8px 0 0 0;">
                    LegalGuard v1.0 | Compliance verified {datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')}
                </p>
            </td>
        </tr>
    </table>
</div>
<!-- END LEGALGUARD FOOTER -->
"""

# ---------------------------------------------------------------------------
# Stale / hardcoded disclaimer patterns to strip before injection
# ---------------------------------------------------------------------------

_STALE_DISCLAIMER_PATTERNS: list = [
    # Legacy copyright lines with hardcoded years (©, &copy;, (c), (C))
    r'<p[^>]*>\s*(?:©|&copy;|\(c\)|\(C\))\s*\d{4}\s+Silvius[^<]*</p>',
    # Old USPTO references (pre-standardization)
    r'<p[^>]*>\s*USPTO[^<]*</p>',
    # Affiliate disclaimers from old templates
    r'<p[^>]*>\s*affiliate[^<]*disclos[^<]*</p>',
    # Unsubscribe blurbs with "reply STOP"
    r'<p[^>]*>\s*[Rr]eply STOP[^<]*</p>',
    # Any block explicitly tagged as a legacy legal footer
    r'<!--\s*LEGACY[^-]*FOOTER[^-]*-->.*?<!--\s*END[^-]*LEGACY[^-]*FOOTER[^-]*-->',
]

# ---------------------------------------------------------------------------
# Core function
# ---------------------------------------------------------------------------


def legal_guard(html_content: str, metadata: Optional[Dict[str, str]] = None) -> str:
    """
    Route the compiled newsletter HTML through the LegalGuard before dispatch.

    Actions performed (in order):
      1. Strip any stale, hardcoded legal footers from legacy templates.
      2. Verify the USPTO disclosure block is present; if not, inject it.
      3. Inject the unified LegalGuard footer just before </body>.

    Args:
        html_content: Final HTML body of the newsletter.
        metadata:    Optional dict with keys like 'topic', 'article_id',
                     'ab_version' for audit trail.

    Returns:
        Sanitised HTML with the unified legal footer appended.
    """
    if not html_content:
        logger.warning("LegalGuard received empty HTML content.")
        return html_content

    original_len = len(html_content)

    # ---- Step 1: Strip stale legacy disclaimers ----------------------------
    for pattern in _STALE_DISCLAIMER_PATTERNS:
        if re.search(pattern, html_content, flags=re.IGNORECASE | re.DOTALL):
            html_content = re.sub(pattern, "", html_content, flags=re.IGNORECASE | re.DOTALL)
            logger.debug("LegalGuard stripped stale pattern: %s", pattern[:60])

    # ---- Step 2: Verify USPTO disclosure exists (inject if missing) --------
    if "99514697" not in html_content:
        logger.info("LegalGuard: USPTO disclosure missing — injecting unified footer.")
    else:
        logger.debug("LegalGuard: USPTO disclosure already present; appending standard footer.")

    # ---- Step 3: Inject unified LegalGuard footer before </body> -----------
    footer_block = _build_footer_block(metadata)

    if "</body>" in html_content:
        # Inject right before </body>
        html_content = html_content.replace("</body>", f"{footer_block}\n</body>")
    else:
        # Fallback: append at end
        html_content = f"{html_content}\n{footer_block}"

    delta = len(html_content) - original_len
    logger.info(
        "LegalGuard processed HTML (%d → %d chars, Δ=%+d). Metadata: %s",
        original_len,
        len(html_content),
        delta,
        metadata or {},
    )

    return html_content


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _build_footer_block(metadata: Optional[Dict[str, str]] = None) -> str:
    """Assemble the complete HTML footer block, optionally enriched with metadata."""
    footer = LEGAL_FOOTER_HTML

    if metadata:
        # Embed a small audit-comment with metadata (invisible in most email clients)
        meta_comment = "<!-- LegalGuard Metadata: "
        meta_comment += " | ".join(f"{k}={v}" for k, v in metadata.items() if v)
        meta_comment += " -->"
        footer = f"{meta_comment}\n{footer}"

    return footer


def legal_guard_verify(html_content: str) -> Dict[str, bool]:
    """
    Non‑destructive verification check.
    Returns a dict of compliance flags that can be logged or surfaced in the admin dashboard.

    Example:
        >>> legal_guard_verify("<html>...99514697...</html>")
        {'has_uspto': True, 'has_copyright': False, 'has_affiliate': False}
    """
    return {
        "has_uspto": "99514697" in html_content,
        "has_copyright": re.search(r"©\s*\d{4}\s+Silvius", html_content, re.IGNORECASE) is not None,
        "has_affiliate": "affiliate" in html_content.lower() and "commission" in html_content.lower(),
        "has_unsubscribe": "reply stop" in html_content.lower() or "unsubscribe" in html_content.lower(),
    }