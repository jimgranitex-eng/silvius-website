"""
Integration tests: full flow from trial signup to unlock.
"""
import importlib
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class TestIntegration(unittest.TestCase):
    """End-to-end integration tests."""

    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        os.environ['DB_PATH'] = os.path.join(cls.temp_dir.name, 'test.db')
        os.environ['ADMIN_API_KEY'] = 'test-admin-key'
        os.environ['SKIP_INIT_SEED'] = '1'
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'

        import app as app_module
        cls.app_module = importlib.reload(app_module)
        cls.client = cls.app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def setUp(self):
        for table in ('subscribers', 'content_reservoir', 'delivery_logs', 'issue_ratings'):
            try:
                self.app_module.execute_sql(f'DELETE FROM {table}', commit=True)
            except Exception:
                pass

    def test_trial_signup_sends_unlock_email_with_valid_token(self):
        """Full flow: insert content -> signup -> verify email contains valid HMAC token."""
        article_html = '<h2>Integration Test Brief</h2><p>Secure content for testing.</p>'
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, CURRENT_TIMESTAMP)",
            ('General', self.app_module.sanitize_article_html(article_html)),
            commit=True,
        )

        captured = {}

        def fake_send(target_email, subject, html_content, **kwargs):
            captured['email'] = target_email
            captured['subject'] = subject
            captured['html'] = html_content
            return True

        with mock.patch.object(self.app_module, 'delivery_agent_send', side_effect=fake_send):
            response = self.client.post('/start-trial', json={
                'email': 'integration@test.com',
                'preferred_topic': 'General'
            })

        self.assertEqual(response.status_code, 200)
        self.assertIn('Unlock My Edition', captured.get('html', ''))

        # Extract token from the email HTML
        import re
        match = re.search(r'token=([^&"\']+)', captured.get('html', ''))
        self.assertIsNotNone(match, "No token found in email HTML")
        token = match.group(1)

        # Verify the token is valid HMAC
        email, article_id = self.app_module._verify_token(token)
        self.assertEqual(email, 'integration@test.com')
        self.assertIsNotNone(article_id)

    def test_unlock_with_valid_token_succeeds(self):
        """Verify that a valid HMAC token allows access to the VIP portal."""
        article_html = '<h2>Valid Token Test</h2><p>Content here.</p>'
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 1, CURRENT_TIMESTAMP)",
            ('General', article_html),
            commit=True,
        )
        row = self.app_module.fetch_one("SELECT id FROM content_reservoir LIMIT 1")
        token = self.app_module._sign_token('user@test.com', str(row['id']))

        response = self.client.get(f'/api/unlock-edition?token={token}')
        self.assertEqual(response.status_code, 200)
        self.assertIn('Valid Token Test', response.get_data(as_text=True))

    def test_unlock_with_invalid_token_rejected(self):
        """Verify that a bad/tampered token returns 401."""
        response = self.client.get('/api/unlock-edition?token=garbage-token-123')
        self.assertEqual(response.status_code, 401)

    def test_unlock_with_expired_token_rejected(self):
        """Verify that an expired token returns 401."""
        article_html = '<h2>Expired</h2><p>Content.</p>'
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, CURRENT_TIMESTAMP)",
            ('General', article_html),
            commit=True,
        )
        row = self.app_module.fetch_one("SELECT id FROM content_reservoir LIMIT 1")
        # Create token with 0-hour expiry (already expired)
        import time
        from security import sign_token
        token = sign_token(self.app_module.TOKEN_SECRET, 'user@test.com', str(row['id']), expiry_hours=0)
        time.sleep(0.01)

        response = self.client.get(f'/api/unlock-edition?token={token}')
        self.assertEqual(response.status_code, 401)

    def test_unlock_without_token_rejected(self):
        """L-1 (Fix Wave 2, 2026-12-10): anonymous access is REFUSED.

        This test previously asserted the opposite — that a bare
        request with no token served the latest article. That
        behaviour was leak L-1 of the 2026-12-10 sweep (the whole
        reservoir anonymously enumerable via ?article=<id>) and the
        fix closed it: the signed token is the entitlement, exactly
        as on every other paid surface."""
        article_html = '<h2>Latest Article</h2><p>Current content.</p>'
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, CURRENT_TIMESTAMP)",
            ('General', article_html),
            commit=True,
        )
        response = self.client.get('/api/unlock-edition')
        self.assertEqual(response.status_code, 401)
        response = self.client.get('/api/unlock-edition?article=1')
        self.assertEqual(response.status_code, 401)

    def test_admin_endpoints_require_auth(self):
        """All admin endpoints should reject unauthenticated requests."""
        response = self.client.get('/api/admin/stats')
        self.assertIn(response.status_code, (401, 403))

    def test_admin_endpoints_accept_header_key(self):
        """Admin endpoints should accept X-Admin-Key header."""
        response = self.client.get('/api/admin/stats', headers={'X-Admin-Key': 'test-admin-key'})
        self.assertEqual(response.status_code, 200)

    def test_rate_limiting_on_trial_signup(self):
        """Verify rate limiting blocks excessive signups."""
        article_html = '<h2>Rate Test</h2><p>Content.</p>'
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at) VALUES (?, ?, 0, CURRENT_TIMESTAMP)",
            ('General', article_html),
            commit=True,
        )

        # Customer-Journey Fix Wave (Finding 8): a signup now waits,
        # bounded, for its welcome send's outcome before answering —
        # with live generation in the loop, thirteen posts would
        # outlast the limiter's 60-second window and the limit would
        # never trip. Generation is stubbed here (the seeded article
        # is claimed instead) so the limiter is what is measured;
        # the send itself was already mocked for the same reason.
        with mock.patch.object(self.app_module, 'delivery_agent_send', return_value=True), \
                mock.patch.object(self.app_module, 'seed_reservoir_if_empty', return_value=False):
            # Hit the rate limit
            for i in range(12):
                self.client.post('/start-trial', json={'email': f'user{i}@test.com', 'preferred_topic': 'General'})
            # This should be rate limited
            response = self.client.post('/start-trial', json={'email': 'blocked@test.com', 'preferred_topic': 'General'})
            self.assertEqual(response.status_code, 429)


if __name__ == '__main__':
    unittest.main(verbosity=2)
