# agents/delivery_agent.py
"""Mailroom (Delivery): small wrapper around Resend (or simulated sends).

Provides delivery_agent_send(target_email, subject, html_content, api_key, allow_sim=False)
which returns True on success, False on failure.
"""
import logging
import requests
import os


def delivery_agent_send(target_email, subject, html_content, api_key, allow_sim=False):
    logger = logging.getLogger(__name__)

    if not api_key:
        if allow_sim:
            logger.warning("SIMULATED SEND to %s", target_email)
            return True
        return False

    try:
        # One sender identity (Customer-Journey Fix Wave, Finding 9).
        sender_email = os.environ.get('SENDER_EMAIL', 'hello@silvius.world')
        response = requests.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"from": sender_email, "to": [target_email], "subject": subject, "html": html_content},
            timeout=20,
        )
        return 200 <= int(getattr(response, 'status_code', 0)) < 300
    except Exception as e:
        logger.error("Delivery Failed: %s", str(e))
        return False
