"""
legal_guard.py – Legal footer middleware for Silvius Prime
=================================================================
Interception layer injected immediately before the dispatch API
(Resend / HTTP POST).

Responsibilities:
  - Verify or inject a standardized legal footer into every
    outgoing newsletter HTML.
  - Standard affiliate disclosure language (FTC-compliant)
  - Copyright mapping (current year + brand)
  - Strip any stale, hardcoded disclaimers from legacy templates
    before appending the unified block.

CURATION FIX (2026-12-08): the former USPTO trademark disclosure is
REMOVED — U.S. Serial No. 99514697 is DEAD (abandoned 2026-08-13, per
the house clearance memo of 2026-11-03) and the claimant was never the
merchant entity; printing it was false marking. The former
"LegalGuard v1.0 | Compliance verified <timestamp>" self-stamp is
REMOVED with it — it claimed a compliance review this heuristic
footer does not perform. Rights/republication checking is performed
for real by asset_registry.legal_policy_check at the send choke
point (app.py delivery_agent_send).

Usage (inside delivery.py or app.py):
    from legal_guard import legal_guard

    html_body = legal_guard(html_body)   # before dispatch
"""

import logging
import os
import re
from datetime import datetime
from typing import Dict, Optional

logger = logging.getLogger("silvius.legal_guard")

# ---------------------------------------------------------------------------
# Footer branding (Phase 5 §2, 2026-12-08) — config values, never hard-coded
# ---------------------------------------------------------------------------
# Legal form — SETTLED (James, 2026-12-08 02:16 ET, the Farland signature
# standard of record). Ships as-is.
SIGNATURE_LEGAL: str = os.environ.get(
    'FOOTER_SIGNATURE_LEGAL',
    'J. Farland, Authorized Representative — FARLAND AND SON INC.')
# Public layer of the same standard.
SIGNATURE_PUBLIC: str = os.environ.get('FOOTER_SIGNATURE_PUBLIC', 'Silvius Editorial')
# Display line — SWITCHABLE (§2.3): (A) 'J. Farland — Silvius World' is live;
# (B) 'Farland' is Hydra MSG-11's display refinement, prepared. Flip with the
# FOOTER_DISPLAY_NAME env value when the display ruling lands; nothing else moves.
DISPLAY_NAME: str = os.environ.get('FOOTER_DISPLAY_NAME', 'J. Farland — Silvius World')
# CAN-SPAM postal address (§2.2): a single named config value. The address text
# is JAMES-SUPPLIED (sitting item J-1) — until FOOTER_POSTAL_ADDRESS is set the
# footer carries the honest pending token, never a placeholder street address.
POSTAL_ADDRESS: str = os.environ.get(
    'FOOTER_POSTAL_ADDRESS', '[[POSTAL-ADDRESS-PENDING-JAMES]]')

# ---------------------------------------------------------------------------
# Constants – legal boilerplate that ships on every newsletter
# ---------------------------------------------------------------------------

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
    "To unsubscribe, use the one-click unsubscribe link in this email — it takes effect immediately."
)

# ---------------------------------------------------------------------------
# HTML block injected at the very bottom of every newsletter, before </body>
# ---------------------------------------------------------------------------

LEGAL_FOOTER_HTML: str = f"""
<!-- ══════════════════════════════════════════════════════════════ -->
<!-- LEGAL FOOTER – DO NOT REMOVE                                  -->
<!-- ══════════════════════════════════════════════════════════════ -->
<div class="silvius-legal-footer" style="max-width:600px;margin:40px auto 0 auto;padding:20px 15px;border-top:1px solid #1e293b;background-color:#0a0f19;font-family:'Helvetica Neue',Helvetica,Arial,sans-serif;text-align:center;">
    <table border="0" cellpadding="0" cellspacing="0" width="100%%" style="max-width:600px;margin:0 auto;">
        <tr>
            <td style="padding:10px 0;">
                <p style="font-size:10px;color:#475569;line-height:1.6;margin:0 0 8px 0;">
                    <strong style="color:#94a3b8;">AFFILIATE DISCLOSURE:</strong>
                    {AFFILIATE_DISCLOSURE}
                </p>
                <p style="font-size:10px;color:#64748b;line-height:1.6;margin:0 0 8px 0;">
                    {COPYRIGHT_LINE}
                </p>
                <p style="font-size:9px;color:#475569;line-height:1.5;margin:0 0 8px 0;">
                    {SIGNATURE_PUBLIC} · {DISPLAY_NAME}<br>
                    {SIGNATURE_LEGAL}
                </p>
                <p style="font-size:9px;color:#475569;line-height:1.5;margin:0 0 8px 0;">
                    {POSTAL_ADDRESS}
                </p>
                <p style="font-size:9px;color:#475569;line-height:1.5;margin:0;">
                    {UNSUBSCRIBE_BLURB}
                </p>
            </td>
        </tr>
    </table>
</div>
<!-- END LEGAL FOOTER -->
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
      1. Strip any stale, hardcoded legal footers from legacy templates
         (including any legacy USPTO trademark line — the serial is dead;
         see the module header).
      2. Inject the unified legal footer just before </body>.

    Args:
        html_content: Final HTML body of the newsletter.
        metadata:    Optional dict with keys like 'topic', 'article_id',
                     'ab_version' for audit trail.

    Returns:
        Sanitised HTML with the unified legal footer appended.
    """
    if not html_content:
        logger.warning("Legal footer received empty HTML content.")
        return html_content

    original_len = len(html_content)

    # ---- Step 1: Strip stale legacy disclaimers ----------------------------
    for pattern in _STALE_DISCLAIMER_PATTERNS:
        if re.search(pattern, html_content, flags=re.IGNORECASE | re.DOTALL):
            html_content = re.sub(pattern, "", html_content, flags=re.IGNORECASE | re.DOTALL)
            logger.debug("Legal footer stripped stale pattern: %s", pattern[:60])

    # ---- Step 2: the barred trademark serial must never ship ---------------
    if "99514697" in html_content:
        logger.warning("Legal footer: barred USPTO serial 99514697 present in content — stripped by the stale-pattern pass or flagged here; footer appended without it.")

    # ---- Step 3: Inject unified legal footer before </body> ----------------
    footer_block = _build_footer_block(metadata)

    if "</body>" in html_content:
        # Inject right before </body>
        html_content = html_content.replace("</body>", f"{footer_block}\n</body>")
    else:
        # Fallback: append at end
        html_content = f"{html_content}\n{footer_block}"

    delta = len(html_content) - original_len
    logger.info(
        "Legal footer processed HTML (%d → %d chars, Δ=%+d). Metadata: %s",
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
        meta_comment = "<!-- Legal Footer Metadata: "
        meta_comment += " | ".join(f"{k}={v}" for k, v in metadata.items() if v)
        meta_comment += " -->"
        footer = f"{meta_comment}\n{footer}"

    return footer


def legal_guard_verify(html_content: str) -> Dict[str, bool]:
    """
    Non‑destructive verification check.
    Returns a dict of compliance flags that can be logged or surfaced in the admin dashboard.

    Example:
        >>> legal_guard_verify("<html>...© 2026 Silvius...</html>")
        {'has_barred_uspto_claim': False, 'has_copyright': True, ...}

    'has_barred_uspto_claim' is an ALARM flag: True means the dead
    serial's false trademark line is present and must not ship.
    """
    return {
        "has_barred_uspto_claim": "99514697" in html_content,
        "has_self_stamp": "compliance verified" in html_content.lower(),
        "has_copyright": re.search(r"©\s*\d{4}\s+Silvius", html_content, re.IGNORECASE) is not None,
        "has_affiliate": "affiliate" in html_content.lower() and "commission" in html_content.lower(),
        "has_unsubscribe": "unsubscribe" in html_content.lower(),
    }