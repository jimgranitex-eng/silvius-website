"""
Security primitives for Silvius Empire.
HMAC tokens, CSRF protection, rate limiting.
"""
import hashlib
import hmac
import base64
import os
import time
import secrets
from typing import Optional, Tuple

from flask import session


def sign_token(token_secret: str, email: str, article_id: str, expiry_hours: int = 24) -> str:
    """Create an HMAC-SHA256 signed token: base64(email|article_id|expiry|signature)."""
    expiry = int(time.time()) + (expiry_hours * 3600)
    payload = f"{email}|{article_id}|{expiry}"
    sig = hmac.new(token_secret.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()[:16]
    return base64.urlsafe_b64encode(f"{payload}|{sig}".encode('utf-8')).decode('utf-8')


def verify_token(token_secret: str, token: str) -> Tuple[Optional[str], Optional[str]]:
    """Verify an HMAC-signed token. Returns (email, article_id) or (None, None) if invalid."""
    try:
        decoded = base64.urlsafe_b64decode(token).decode('utf-8')
        parts = decoded.split('|')
        if len(parts) != 4:
            return None, None
        email, article_id, expiry, sig = parts
        if int(expiry) < time.time():
            return None, None
        payload = f"{email}|{article_id}|{expiry}"
        expected_sig = hmac.new(token_secret.encode('utf-8'), payload.encode('utf-8'), hashlib.sha256).hexdigest()[:16]
        if not hmac.compare_digest(sig, expected_sig):
            return None, None
        return email, article_id
    except Exception:
        return None, None


def generate_csrf_token() -> str:
    """Generate and store a CSRF token in the session."""
    if '_csrf_token' not in session:
        session['_csrf_token'] = secrets.token_hex(32)
    return session['_csrf_token']


def validate_csrf_token(req) -> bool:
    """Validate CSRF token from form data, JSON body, or X-CSRF-Token header.
    GET/HEAD/OPTIONS are exempt (safe methods).
    """
    if req.method in ('GET', 'HEAD', 'OPTIONS'):
        return True
    # Check header first (for AJAX/SPA clients)
    token = req.headers.get('X-CSRF-Token', '')
    if not token:
        token = req.form.get('_csrf_token', '')
    if not token:
        try:
            data = req.get_json(silent=True) or {}
            token = data.get('_csrf_token', '')
        except Exception:
            pass
    session_token = session.get('_csrf_token', '')
    if not session_token or not token:
        return False
    return secrets.compare_digest(session_token, token)


class RateLimiter:
    """In-memory token bucket rate limiter."""

    def __init__(self, max_tokens: int = 10, window_seconds: int = 60):
        self.max_tokens = max_tokens
        self.window = window_seconds
        self._bucket: dict = {}

    def allow(self, key: str) -> bool:
        """Returns True if request is allowed, False if rate-limited."""
        now = time.time()
        timestamps = self._bucket.get(key, [])
        timestamps = [t for t in timestamps if now - t < self.window]
        if len(timestamps) >= self.max_tokens:
            self._bucket[key] = timestamps
            return False
        timestamps.append(now)
        self._bucket[key] = timestamps
        return True
