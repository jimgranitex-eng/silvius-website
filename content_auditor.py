"""
A++ Content Auditor - Content Quality Gate for Newsletter Empire
===================================================================
Provides A++ Quality Gate hooks for content validation without modifying
existing smart_pipeline_router. Can be imported and used as decorator
or wrapper without modifying existing router code.

Features:
- A++ Quality Gate: Compliance scoring, auto-approval thresholds
- Legal/Compliance: Auto-approval thresholds, manual review triggers
- Content Quality: Depth scoring, promotional flagging, topic relevance
- Vault Image Validation: Final image gate before render
- HMAC Token Integration: Tamper-proof unlock tokens

Integration:
    from content_auditor import ContentAuditor, audit_content_quality
    
    # Option 1: Direct call
    audit_result = audit_content_quality(topic, title, content, image_url)
    
    # Option 2: Decorator on generation function
    @audit_content_quality
    def my_generate_function(topic):
        return generate_content(topic)
"""

import re
import hashlib
import hmac
import base64
import time
import logging
from typing import Dict, Any, Optional, Callable, List
from datetime import datetime

logger = logging.getLogger('silvius.content_auditor')

# =============================================================================
# A++ QUALITY GATE CONFIGURATION
# =============================================================================

AUDIT_CONFIG = {
    # Compliance scoring thresholds
    'auto_approve_threshold': 80,      # Score >= 80 = auto-approved
    'manual_review_threshold': 50,     # Score < 50 = manual review required
    'min_content_length': 500,         # Minimum characters for depth
    'premium_depth_threshold': 2500,   # Premium content threshold
    
    # Topic relevance
    'topic_keyword_weight': 10,        # Points per keyword match in title
    'max_topic_boost': 20,             # Max topic relevance boost
    
    # Penalties
    'thin_content_penalty': -25,       # < 500 chars
    'promotional_penalty': -10,        # Per promotional pattern
    
    # Image validation
    'min_image_size_kb': 15,           # 15KB minimum
    'trusted_cdn_domains': [
        'images.unsplash.com',
        'images.pexels.com',
    ],
}

# Promotional/junk patterns
PROMOTIONAL_PATTERNS = [
    r'buy\s+now',
    r'click\s+here',
    r'limited\s+offer',
    r'discount\s+code',
    r'sponsored',
    r'affiliate',
    r'commission',
]

# =============================================================================
# HMAC TOKEN UTILITIES (Tamper-proof unlock tokens)
# =============================================================================

def _get_token_secret() -> str:
    """Get token secret from environment or Flask secret."""
    import os
    from flask import current_app
    try:
        return os.environ.get('TOKEN_SECRET') or current_app.secret_key
    except RuntimeError:
        return os.environ.get('TOKEN_SECRET', 'fallback-secret-change-in-production')


def sign_unlock_token(email: str, article_id: str, expiry_hours: int = 24) -> str:
    """Create HMAC-SHA256 signed token: base64(email|article_id|expiry|signature)."""
    expiry = int(time.time()) + (expiry_hours * 3600)
    payload = f"{email}|{article_id}|{expiry}"
    secret = _get_token_secret().encode('utf-8')
    sig = hmac.new(secret, payload.encode('utf-8'), hashlib.sha256).hexdigest()[:16]
    token = base64.urlsafe_b64encode(f"{payload}|{sig}".encode('utf-8')).decode('utf-8')
    return token


def verify_unlock_token(token: str) -> tuple[Optional[str], Optional[str]]:
    """Verify HMAC-signed token. Returns (email, article_id) or (None, None)."""
    try:
        decoded = base64.urlsafe_b64decode(token).decode('utf-8')
        parts = decoded.split('|')
        if len(parts) != 4:
            return None, None
        email, article_id, expiry, sig = parts
        
        # Check expiry
        if int(expiry) < time.time():
            return None, None
        
        # Verify signature
        payload = f"{email}|{article_id}|{expiry}"
        secret = _get_token_secret().encode('utf-8')
        expected_sig = hmac.new(secret, payload.encode('utf-8'), hashlib.sha256).hexdigest()[:16]
        if not hmac.compare_digest(sig, expected_sig):
            return None, None
            
        return email, article_id
    except Exception:
        return None, None


# =============================================================================
# CONTENT AUDITOR CLASS
# =============================================================================

class ContentAuditor:
    """
    A++ Content Auditor - Quality gate for newsletter content.
    
    Usage:
        auditor = ContentAuditor()
        result = auditor.audit(topic, title, content, image_url)
        
        if result['auto_approved']:
            # Send immediately
        elif result['requires_manual_review']:
            # Queue for manual review
    """
    
    def __init__(self, config: Optional[Dict] = None):
        self.config = {**AUDIT_CONFIG, **(config or {})}
        self.logger = logging.getLogger('silvius.content_auditor')
    
    def audit(self, 
              topic: str,
              title: str,
              content_html: str,
              image_url: Optional[str] = None,
              source_url: Optional[str] = None) -> Dict[str, Any]:
        """
        Perform full A++ compliance audit on content.
        
        Returns:
            {
                'status': 'approved' | 'pending_manual' | 'rejected',
                'auto_approved': bool,
                'requires_manual_review': bool,
                'compliance_score': int (0-100),
                'notes': str,
                'checks': {
                    'topic_relevance': int,
                    'content_depth': int,
                    'promotional_flags': int,
                    'image_valid': bool,
                    'image_source': 'scraped' | 'vault' | 'none',
                }
            }
        """
        score = 60  # Starting grade: D (Standard baseline)
        notes = ["Local A++ heuristic engine active."]
        checks = {}
        
        # ---- 1. Topic Relevance ----
        relevance_score = self._check_topic_relevance(topic, title)
        score += relevance_score
        checks['topic_relevance'] = relevance_score
        if relevance_score > 0:
            notes.append(f"Topic relevance boost: +{relevance_score}")
        
        # ---- 2. Content Depth ----
        depth_score = self._check_content_depth(content_html)
        score += depth_score
        checks['content_depth'] = depth_score
        if depth_score > 0:
            notes.append(f"Depth bonus: +{depth_score}")
        
        # ---- 3. Promotional/Junk Flags ----
        promo_penalty = self._check_promotional_content(content_html)
        score += promo_penalty
        checks['promotional_flags'] = abs(promo_penalty) // 10
        if promo_penalty < 0:
            notes.append(f"Promotional penalty: {promo_penalty}")
        
        # ---- 4. Image Validation ----
        image_valid, image_source = self._validate_image(image_url) if image_url else (False, 'none')
        checks['image_valid'] = image_valid
        checks['image_source'] = image_source
        if image_valid:
            notes.append(f"Image validated ({image_source})")
        
        # ---- Final Score & Status ----
        score = max(0, min(100, score))
        
        if score >= self.config['auto_approve_threshold']:
            status = 'approved'
            auto_approved = True
            manual_review = False
        elif score >= self.config['manual_review_threshold']:
            status = 'pending_manual'
            auto_approved = False
            manual_review = True
        else:
            status = 'rejected'
            auto_approved = False
            manual_review = True
        
        return {
            'status': status,
            'auto_approved': auto_approved,
            'requires_manual_review': manual_review,
            'compliance_score': score,
            'notes': " | ".join(notes),
            'checks': checks,
        }
    
    def _check_topic_relevance(self, topic: str, title: str) -> int:
        """Boost score based on topic keyword density in title."""
        if not title or not topic:
            return 0
        words = str(topic).lower().split()
        match_count = sum(1 for w in words if w in title.lower())
        if match_count > 0:
            boost = min(self.config['max_topic_boost'], match_count * self.config['topic_keyword_weight'])
            return boost
        return 0
    
    def _check_content_depth(self, content_html: str) -> int:
        """Score based on content length (depth)."""
        if not content_html:
            return -25
        text = re.sub(r'<[^>]+>', '', str(content_html))
        length = len(text)
        if length > self.config['premium_depth_threshold']:
            return 15
        elif length > self.config['min_content_length']:
            return 0
        else:
            return self.config['thin_content_penalty']
    
    def _check_promotional_content(self, content_html: str) -> int:
        """Penalize promotional/junk patterns."""
        if not content_html:
            return 0
        text = str(content_html).lower()
        penalty = 0
        for pattern in PROMOTIONAL_PATTERNS:
            if re.search(pattern, text):
                penalty += self.config['promotional_penalty']
        return penalty
    
    def _validate_image(self, image_url: Optional[str]) -> tuple[bool, str]:
        """Validate image URL - returns (is_valid, source_type)."""
        if not image_url:
            return False, 'none'
        
        # Check if from trusted CDN
        for domain in AUDIT_CONFIG['trusted_cdn_domains']:
            if domain in image_url:
                return True, 'trusted_cdn'
        
        # Check for obvious junk
        if is_likely_logo_or_junk(image_url):
            return False, 'logo_junk'
        
        # Quick HEAD request for size/type
        try:
            import requests
            resp = requests.head(image_url, timeout=3, allow_redirects=True)
            if resp.ok:
                content_length = resp.headers.get('Content-Length')
                if content_length and int(content_length) < AUDIT_CONFIG['min_image_size_kb'] * 1024:
                    return False, 'too_small'
                content_type = resp.headers.get('Content-Type', '').lower()
                if 'image' in content_type:
                    return True, 'validated'
        except Exception:
            pass
        
        # If URL is from known good CDN, trust it
        if image_url.startswith(('https://images.unsplash.com/', 'https://images.pexels.com/')):
            return True, 'trusted_cdn'
        
        return False, 'unvalidated'


# =============================================================================
# HELPER FUNCTIONS (Available for import)
# =============================================================================

def is_likely_logo_or_junk(url: str) -> bool:
    """Quick heuristic to detect logos/icons/junk. No network calls."""
    if not url:
        return False
    u = url.lower()
    if any(u.startswith(s) for s in ('data:image/', 'blob:')):
        return True
    if any(h in u for h in ('googleusercontent.com', 'gstatic.com')):
        return True
    if any(k in u for k in ('logo', 'icon', 'favicon')):
        return True
    path = urlparse(u).path if '://' in u else u
    if path:
        if path.endswith(('.ico', '.svg')) or '/favicon' in path.lower():
            return True
        if re.search(r'/\d{1,4}x\d{1,4}/', path):
            return True
    return False


def audit_content_quality(topic: str,
                          title: str,
                          content_html: str,
                          image_url: Optional[str] = None,
                          source_url: Optional[str] = None) -> Dict[str, Any]:
    """
    Convenience function for direct audit call.
    
    Returns full audit result dict.
    """
    auditor = ContentAuditor()
    return auditor.audit(topic, title, content_html, image_url, source_url)


def audit_content_quality(func: Callable) -> Callable:
    """
    Decorator to auto-audit content generated by a function.
    
    The decorated function must return a dict with:
    - 'topic': str
    - 'title': str  
    - 'html': str (or 'content_html')
    - 'image_url': str (optional)
    
    The wrapper adds 'audit_result' to the returned dict.
    """
    def wrapper(*args, **kwargs):
        result = func(*args, **kwargs)
        if isinstance(result, dict) and 'topic' in result and 'html' in result:
            audit = audit_content_quality(
                topic=result.get('topic', ''),
                title=result.get('title', ''),
                content_html=result.get('html', '') or result.get('content_html', ''),
                image_url=result.get('image_url')
            )
            result['audit_result'] = audit
        return result
    return wrapper


# =============================================================================
# INTEGRATION HOOK: wrap_smart_pipeline_router
# =============================================================================

def create_audited_router(original_router: Callable) -> Callable:
    """
    Wrap the existing smart_pipeline_router with A++ Quality Gate.
    
    Returns a new function that:
    1. Calls original router
    2. Audits each generated article
    3. Only returns articles that pass A++ gate (or marks for review)
    
    Usage:
        from app import smart_pipeline_router
        from content_auditor import create_audited_router
        
        audited_router = create_audited_router(smart_pipeline_router)
        articles = audited_router("Travel")
    """
    def audited_router(topic: str) -> List[Dict]:
        articles = original_router(topic)
        if not articles:
            return []
        
        audited = []
        for article in articles:
            # Audit each article
            audit = audit_content_quality(
                topic=article.get('topic', topic),
                title=article.get('title', ''),
                content_html=article.get('html', '') or article.get('content', ''),
                image_url=article.get('image_url')
            )
            article['audit_result'] = audit
            
            # Mark for review or auto-approve
            if audit['auto_approved']:
                article['status'] = 'auto_approved'
            elif audit['requires_manual_review']:
                article['status'] = 'pending_review'
            else:
                article['status'] = 'rejected'
            
            # Only pass through auto-approved (or all with status flags)
            audited.append(article)
        
        logger.info(f"[AUDIT] Topic '{topic}': {len(articles)} generated, "
                   f"{sum(1 for a in audited if a.get('status') == 'auto_approved')} auto-approved")
        return audited
    
    return audited_router


# =============================================================================
# EXPORTS
# =============================================================================

__all__ = [
    'ContentAuditor',
    'audit_content_quality',
    'audit_content_quality',
    'create_audited_router',
    'sign_unlock_token',
    'verify_unlock_token',
    'AUDIT_CONFIG',
]