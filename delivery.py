"""
Email delivery system for Silvius Empire.
3-tier fallback: Resend SDK -> HTTP POST -> Simulation -> Blocked.

All delivery attempts are logged to delivery_logs table.
"""
import os
import time
import logging
import datetime
from typing import Optional

import requests

from db import execute_sql

try:
    from legal_guard import legal_guard
except ImportError:
    legal_guard = None

logger = logging.getLogger('silvius.delivery')


def delivery_agent_send(
    target_email: str,
    subject: str,
    html_content: str,
    get_app_setting_fn=None,
    resend_client=None,
) -> bool:
    """Send email via Resend SDK if available, otherwise fall back to HTTP.
    Always record an entry in delivery_logs.

    Args:
        target_email: Recipient email address
        subject: Email subject line
        html_content: HTML body
        get_app_setting_fn: Function to check app settings (kill switch, etc.)
        resend_client: Initialized Resend SDK client (optional)
    """
    sender = os.environ.get('SENDER_EMAIL', 'onboarding@resend.dev')
    display = os.environ.get('SENDER_DISPLAY_NAME', 'Silvius Empire')
    api_key = os.environ.get('RESEND_API_KEY', '')

    # Security gates
    if get_app_setting_fn:
        if get_app_setting_fn('system_killed') == '1':
            logger.warning("[HALT] Delivery to %s blocked: System Kill Switch is ACTIVE.", target_email)
            return False
        if get_app_setting_fn('division_active_delivery', '1') == '0':
            logger.warning("[HALT] Delivery to %s blocked: Delivery Division is INACTIVE.", target_email)
            return False

    # Suppression gate (Assurance Pass 2026-12-10, Leg 7 — mirrors app.py's
    # choke-point guard): a subscriber row in cancelled/unsubscribed status
    # is never mailed, whichever caller asks. Non-subscribers pass; a lookup
    # failure refuses (fail-closed).
    try:
        from db import fetch_one as _fetch_one
        _sub_row = _fetch_one("SELECT status FROM subscribers WHERE email = ?", (target_email,))
    except Exception as _sup_e:
        logger.warning("[SUPPRESSION-GATE] Delivery to %s refused: status lookup failed: %s", target_email, _sup_e)
        return False
    if _sub_row and str(_sub_row.get('status') or '').strip().lower() in ('cancelled', 'unsubscribed'):
        logger.warning("[SUPPRESSION-GATE] Delivery to %s refused: subscriber status=%s", target_email, _sub_row.get('status'))
        return False

    # Create audit row
    log_id = None
    try:
        log_id = execute_sql(
            """INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at)
               VALUES (?, ?, 'pending', ?, CURRENT_TIMESTAMP)""",
            (target_email, subject, 'queued'),
            commit=True,
            fetch_lastrowid=True,
        )
    except Exception as e:
        logger.debug('Failed to insert initial delivery log: %s', e)

    # ---- LegalGuard: inject USPTO / affiliate / copyright footer ----
    if legal_guard is not None:
        try:
            html_content = legal_guard(html_content, metadata={
                "target_email": target_email,
                "subject": subject,
            })
        except Exception as lg_err:
            logger.warning("LegalGuard failed (non-blocking): %s", lg_err)

    # Tier 1: Resend SDK
    if resend_client:
        try:
            if hasattr(resend_client, 'emails') and hasattr(resend_client.emails, 'send'):
                resp = resend_client.emails.send({
                    'from': f"{display} <{sender}>",
                    'to': target_email,
                    'subject': subject,
                    'html': html_content,
                })
                _update_log(log_id, 'sent', str(resp))
                return True
        except Exception as e:
            logger.warning('Resend SDK send failed, falling back to HTTP: %s', e)

    # Tier 2: HTTP POST to Resend API
    if api_key and api_key.lower() != 'change-me':
        try:
            payload = {
                'from': f"{display} <{sender}>",
                'to': target_email,
                'subject': subject,
                'html': html_content,
            }
            # Assurance Pass 2026-12-10 (Leg 1/3): stable idempotency key for
            # this logical send (recipient + subject + exact HTML), so a
            # retry of the same send dedupes at Resend instead of doubling.
            import hashlib as _hashlib
            _idem_key = _hashlib.sha256(
                f"{target_email}|{subject}|{html_content}".encode('utf-8', 'ignore')
            ).hexdigest()
            headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json', 'Idempotency-Key': _idem_key}
            r = requests.post('https://api.resend.com/emails', json=payload, headers=headers, timeout=15)
            status = 'sent' if r.ok else 'failed'
            _update_log(log_id, status, f"{r.status_code}:{(r.text or '')[:400]}")
            return r.ok
        except Exception as e:
            logger.error('HTTP send to Resend failed: %s', e)
            _update_log(log_id, 'failed', str(e)[:400])
            return False

    # Tier 3: Simulation (opt-in only)
    if os.environ.get('ALLOW_SIMULATE_DELIVERY', '0') == '1':
        sim_resp = f"SIMULATED - {datetime.datetime.utcnow().isoformat()}"
        _update_log(log_id, 'simulated', sim_resp[:400])
        logger.info('[SIMULATION] Would have sent email to %s', target_email)
        return True

    # Blocked
    _update_log(log_id, 'failed', 'No RESEND_API_KEY configured')
    logger.warning('[BLOCKED] Delivery to %s blocked: No RESEND_API_KEY and simulation not enabled.', target_email)
    return False


def _update_log(log_id: Optional[int], status: str, response: str) -> None:
    """Update a delivery log entry."""
    if not log_id:
        return
    try:
        execute_sql(
            "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
            (status, response[:400], log_id),
            commit=True,
        )
    except Exception:
        pass
