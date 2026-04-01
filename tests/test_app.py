import base64
import importlib
import os
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        os.environ['DB_PATH'] = os.path.join(cls.temp_dir.name, 'test.db')
        os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
        os.environ['SKIP_INIT_SEED'] = '1'
        import app as app_module
        cls.app_module = importlib.reload(app_module)
        cls.client = cls.app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def setUp(self):
        for table in ('subscribers', 'content_reservoir', 'delivery_logs', 'landing_analytics'):
            try:
                self.app_module.execute_sql(f'DELETE FROM {table}', commit=True)
            except Exception:
                pass
        os.environ['ADMIN_API_KEY'] = 'ci-admin-key'

    def test_flash_briefing_fallback_when_article_is_short(self):
        fake_feed = SimpleNamespace(entries=[{
            'title': 'Paywalled fashion story',
            'link': 'https://example.com/story',
            'published': 'Tue, 31 Mar 2026',
            'summary': '<p>Short premium summary from RSS that should become a flash briefing.</p>',
        }])

        class FakeArticle:
            def __init__(self, link):
                self.link = link
                self.text = 'Tiny blocked summary.'

            def download(self):
                return None

            def parse(self):
                return None

        with mock.patch.object(self.app_module.feedparser, 'parse', return_value=fake_feed):
            with mock.patch.dict(sys.modules, {'newspaper': types.SimpleNamespace(Article=FakeArticle)}):
                articles = self.app_module.generate_article_batch('Fashion')

        html = articles[0]
        self.assertIn('rapid-developing story', html)
        self.assertIn('Short premium summary from RSS', html)

    def test_sanitize_newsletter_html_removes_script_tags(self):
        dirty = '<div style="color:#fff">Safe<script>alert(1)</script></div>'
        clean = self.app_module.sanitize_newsletter_html(dirty)
        self.assertIn('Safe', clean)
        self.assertNotIn('<script', clean.lower())

    def test_unlock_edition_renders_archive_titles_and_greeting(self):
        self.app_module.execute_sql(
            "INSERT INTO subscribers (email, plan, join_date, status) VALUES (?, ?, ?, ?)",
            ('alice.smith@example.com', 'Premium', '2026-03-31', 'active'),
            commit=True,
        )
        article_one = '<h2>First Archive Title</h2><p>Brief one.</p>'
        article_two = '<h2>Second Archive Title</h2><p>Brief two.</p>'
        clean_one = self.app_module.sanitize_newsletter_html(article_one)
        clean_two = self.app_module.sanitize_newsletter_html(article_two)
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, is_used, sanitized_at, created_at) VALUES (?, ?, ?, 0, ?, ?)",
            ('Fashion', clean_one, article_one, '2026-03-31T00:00:00', '2026-03-31'),
            commit=True,
        )
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, is_used, sanitized_at, created_at) VALUES (?, ?, ?, 0, ?, ?)",
            ('Fashion', clean_two, article_two, '2026-03-31T00:00:01', '2026-03-31'),
            commit=True,
        )
        row = self.app_module.fetch_one("SELECT id FROM content_reservoir ORDER BY id ASC LIMIT 1")
        token = base64.urlsafe_b64encode(f"alice.smith@example.com|{row[0]}".encode('utf-8')).decode('utf-8')

        response = self.client.get(f'/api/unlock-edition?token={token}&accepted_terms=true')
        body = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn('ALICE', body)
        self.assertIn('First Archive Title', body)
        self.assertIn('Second Archive Title', body)

    def test_admin_routes_fail_closed_without_admin_key(self):
        os.environ['ADMIN_API_KEY'] = ''
        response = self.client.get('/api/admin/seed-status', headers={'X-Admin-Key': 'anything'})
        self.assertEqual(response.status_code, 503)
        self.assertIn('ADMIN_API_KEY', response.get_data(as_text=True))

    def test_simulated_delivery_is_logged(self):
        ok = self.app_module.delivery_agent_send('demo@example.com', 'Subject line', '<p>Hello</p>')
        row = self.app_module.fetch_one(
            "SELECT target_email, subject, status FROM delivery_logs ORDER BY id DESC LIMIT 1"
        )
        self.assertTrue(ok)
        self.assertIsNotNone(row)
        self.assertEqual(row[0], 'demo@example.com')
        self.assertEqual(row[1], 'Subject line')
        self.assertEqual(row[2], 'simulated')


if __name__ == '__main__':
    unittest.main(verbosity=2)
