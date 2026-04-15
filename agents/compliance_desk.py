# agents/compliance_desk.py
"""Compliance Desk (Legal) - rule-based V7 oversight.

This module acts as a strict pre-vault gatekeeper for generated newsletters.
"""
import logging
import re


def evaluate_content_compliance(html_content, topic, source_domain=""):
    """
    V7 COMPLIANCE OVERWATCH
    Strictly evaluates generated HTML before allowing it into the Content Reservoir.
    Returns a tuple: (is_compliant: bool, reason: str)
    """
    html_blob = str(html_content or '')
    topic_text = str(topic or '')
    topic_lower = topic_text.lower()

    if '<script>' in html_blob.lower() or '<style>' in html_blob.lower() or '[object Object]' in html_blob:
        return False, "REJECTED: Contains leaked script, style, or raw object tags."

    clean_text = re.sub(r'<[^>]+>', ' ', html_blob)
    word_count = len(clean_text.split())
    if word_count < 100:
        return False, f"REJECTED: Content is too short ({word_count} words). Minimum required is 100."

    if '<img ' not in html_blob.lower():
        return False, "REJECTED: Missing required Hero Image block."

    is_culinary_topic = any(k in topic_lower for k in ['food', 'kitchen', 'recipe', 'cooking', 'dining', 'restaurant'])
    has_recipe_block = 'CULINARY INTEL' in html_blob

    if has_recipe_block and not is_culinary_topic:
        return False, f"REJECTED: Culinary Intel recipe block found in non-culinary topic '{topic_text}'."

    return True, "APPROVED: Content meets all V7 premium standards."


def record_legal_review(article_id, review):
    """Placeholder: record a legal review. Currently a no-op that logs.

    Real implementation should write to the `legal_reviews` table.
    """
    logger = logging.getLogger(__name__)
    logger.info('STUB record_legal_review article_id=%s review=%s', article_id, review)
    return True
