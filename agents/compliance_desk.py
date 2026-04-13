# agents/compliance_desk.py
"""Compliance Desk (Legal) - lightweight placeholders.

These are minimal, safe stubs to avoid breaking existing call sites while
we extract and evolve the legal pipeline into its own module.
"""
import logging


def evaluate_content_compliance(topic, original_title='', source_url='', html_content=''):
    """Return a minimal review dict compatible with existing callers.

    This is intentionally conservative: mark items as pending_manual so
    the real legal desk can review later.
    """
    return {
        'status': 'pending_manual',
        'auto_approved': 0,
        'notes': 'Deferred to compliance desk (stub).',
        'compliance_score': 0,
    }


def record_legal_review(article_id, review):
    """Placeholder: record a legal review. Currently a no-op that logs.

    Real implementation should write to the `legal_reviews` table.
    """
    logger = logging.getLogger(__name__)
    logger.info('STUB record_legal_review article_id=%s review=%s', article_id, review)
    return True
