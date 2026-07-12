"""
Tests for the security module: HMAC tokens, CSRF, rate limiting.
"""
import os
import sys
import time
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from security import sign_token, verify_token, RateLimiter


class TestHMACTokens(unittest.TestCase):
    """Test HMAC token signing and verification."""

    def setUp(self):
        self.secret = 'test-secret-key-for-hmac'
        self.email = 'user@example.com'
        self.article_id = '42'

    def test_sign_and_verify_roundtrip(self):
        token = sign_token(self.secret, self.email, self.article_id)
        email, aid = verify_token(self.secret, token)
        self.assertEqual(email, self.email)
        self.assertEqual(aid, self.article_id)

    def test_verify_rejects_tampered_token(self):
        token = sign_token(self.secret, self.email, self.article_id)
        # Tamper with the token
        tampered = token[:-4] + 'XXXX'
        email, aid = verify_token(self.secret, tampered)
        self.assertIsNone(email)
        self.assertIsNone(aid)

    def test_verify_rejects_wrong_secret(self):
        token = sign_token(self.secret, self.email, self.article_id)
        email, aid = verify_token('wrong-secret', token)
        self.assertIsNone(email)
        self.assertIsNone(aid)

    def test_verify_rejects_expired_token(self):
        # Create a token with 0-hour expiry (already expired)
        token = sign_token(self.secret, self.email, self.article_id, expiry_hours=0)
        time.sleep(0.01)  # Ensure expiry
        email, aid = verify_token(self.secret, token)
        self.assertIsNone(email)
        self.assertIsNone(aid)

    def test_verify_rejects_empty_token(self):
        email, aid = verify_token(self.secret, '')
        self.assertIsNone(email)
        self.assertIsNone(aid)

    def test_verify_rejects_garbage(self):
        email, aid = verify_token(self.secret, 'not-a-valid-token!!!')
        self.assertIsNone(email)
        self.assertIsNone(aid)

    def test_different_articles_produce_different_tokens(self):
        t1 = sign_token(self.secret, self.email, '1')
        t2 = sign_token(self.secret, self.email, '2')
        self.assertNotEqual(t1, t2)

    def test_different_emails_produce_different_tokens(self):
        t1 = sign_token(self.secret, 'a@b.com', self.article_id)
        t2 = sign_token(self.secret, 'c@d.com', self.article_id)
        self.assertNotEqual(t1, t2)


class TestRateLimiter(unittest.TestCase):
    """Test in-memory rate limiter."""

    def test_allows_within_limit(self):
        rl = RateLimiter(max_tokens=3, window_seconds=60)
        self.assertTrue(rl.allow('ip:1.2.3.4'))
        self.assertTrue(rl.allow('ip:1.2.3.4'))
        self.assertTrue(rl.allow('ip:1.2.3.4'))

    def test_blocks_over_limit(self):
        rl = RateLimiter(max_tokens=2, window_seconds=60)
        self.assertTrue(rl.allow('ip:1.2.3.4'))
        self.assertTrue(rl.allow('ip:1.2.3.4'))
        self.assertFalse(rl.allow('ip:1.2.3.4'))

    def test_different_keys_independent(self):
        rl = RateLimiter(max_tokens=1, window_seconds=60)
        self.assertTrue(rl.allow('ip:1.1.1.1'))
        self.assertFalse(rl.allow('ip:1.1.1.1'))
        self.assertTrue(rl.allow('ip:2.2.2.2'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
