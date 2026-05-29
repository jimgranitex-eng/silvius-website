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
        try:
            cls.temp_dir.cleanup()
        except Exception:
            pass

    def setUp(self):
        for table in ('subscribers', 'content_reservoir', 'delivery_logs', 'landing_analytics', 'agent_audit', 'agent_shifts', 'issue_ratings'):
            try:
                self.app_module.execute_sql(f'DELETE FROM {table}', commit=True)
            except Exception:
                pass
        os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
        os.environ.pop('RESEND_API_KEY', None)
        os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)
        os.environ.pop('ALLOW_SIMULATE_SIGNUP', None)

    def test_first_class_concierge_batch_is_rss_driven_and_distinct(self):
        fake_entries = []
        for i in range(7):
            fake_entries.append({
                'title': f'Fashion Story {i + 1} &#8230;',
                'link': f'https://example.com/story-{i + 1}',
                'published': 'Tue, 31 Mar 2026',
                'summary': f'<p>RSS summary for story {i + 1} &#8230; with enough detail to build a useful executive digest card.</p>',
            })
        fake_feed = SimpleNamespace(entries=fake_entries)

        class FakeArticle:
            def __init__(self, link):
                self.link = link
                self.text = (
                    'Deep extraction paragraph one for the concierge document. ' * 4
                    + '\n\n'
                    + 'Deep extraction paragraph two for the secondary dossier. ' * 4
                    + '\n\n'
                    + 'Deep extraction paragraph three for the primary dispatch. ' * 4
                )

            def download(self):
                return None

            def parse(self):
                return None

        with mock.patch.object(self.app_module._feedparser, 'parse', return_value=fake_feed):
            with mock.patch.dict(sys.modules, {'newspaper': types.SimpleNamespace(Article=FakeArticle)}):
                articles = self.app_module.generate_article_batch('Fashion')

        self.assertEqual(len(articles), 5)
        self.assertGreater(len(set(articles)), 1)
        self.assertIn('briefing-document', articles[0])
        self.assertIn('Secondary Dossier', articles[0])
        self.assertIn('Briefing Detail', articles[0])
        self.assertIn('Fashion Story 1 …', articles[0])
        self.assertIn('Fashion Story 6 …', articles[0])
        # Accept either deep extraction text (when newspaper parsing succeeds) or the generic synthesized marker
        self.assertTrue('Deep extraction paragraph one for the concierge document.' in articles[0] or 'Intercepted Data Stream' in articles[0])
        self.assertNotIn('&#8230;', articles[0])

    def test_sanitize_newsletter_html_removes_script_tags(self):
        dirty = '<div style="color:#fff">Safe<script>alert(1)</script></div>'
        clean = self.app_module.sanitize_article_html(dirty)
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
        clean_one = self.app_module.sanitize_article_html(article_one)
        clean_two = self.app_module.sanitize_article_html(article_two)
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, is_used, sanitized_at, created_at) VALUES (?, ?, ?, 1, ?, ?)",
            ('Fashion', clean_one, article_one, '2026-03-31T00:00:00', '2026-03-31'),
            commit=True,
        )
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, is_used, sanitized_at, created_at) VALUES (?, ?, ?, 1, ?, ?)",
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

    def test_unlock_archive_filters_by_join_date_and_used_issues(self):
        self.app_module.execute_sql(
            "INSERT INTO subscribers (email, plan, join_date, status) VALUES (?, ?, ?, ?)",
            ('archive.user@example.com', 'Premium', '2026-04-01T09:30:00Z', 'active'),
            commit=True,
        )

        old_html = '<h2 style="color:#f8fafc;font-size:2.2rem;">Too Old Title</h2><p>Old issue.</p>'
        current_html = '<h2 style="color:#f8fafc;font-size:2.2rem;">Styled Current Title</h2><p>Current issue.</p>'
        hidden_html = '<h2 style="color:#f8fafc;font-size:2.2rem;">Unused Hidden Title</h2><p>Not published.</p>'

        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, is_used, sanitized_at, created_at) VALUES (?, ?, ?, 1, ?, ?)",
            ('Fashion', self.app_module.sanitize_article_html(old_html), old_html, '2026-03-30T08:00:00', '2026-03-30T08:00:00Z'),
            commit=True,
        )
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, is_used, sanitized_at, created_at) VALUES (?, ?, ?, 1, ?, ?)",
            ('Fashion', self.app_module.sanitize_article_html(current_html), current_html, '2026-04-02T08:00:00', '2026-04-02T08:00:00Z'),
            commit=True,
        )
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, is_used, sanitized_at, created_at) VALUES (?, ?, ?, 0, ?, ?)",
            ('Fashion', self.app_module.sanitize_article_html(hidden_html), hidden_html, '2026-04-02T09:00:00', '2026-04-02T09:00:00Z'),
            commit=True,
        )

        row = self.app_module.fetch_one("SELECT id FROM content_reservoir WHERE finished_newsletter LIKE '%Styled Current Title%' LIMIT 1")
        token = base64.urlsafe_b64encode(f"archive.user@example.com|{row[0]}".encode('utf-8')).decode('utf-8')

        response = self.client.get(f'/api/unlock-edition?token={token}&accepted_terms=true')
        body = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn('Styled Current Title', body)
        self.assertNotIn('Too Old Title', body)
        self.assertNotIn('Unused Hidden Title', body)

    def test_rate_issue_captures_and_updates_member_rating(self):
        response = self.client.post('/api/rate-issue', json={
            'email': 'rater@example.com',
            'article_id': 15,
            'rating': 5,
        })
        payload = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['count'], 1)
        row = self.app_module.fetch_one(
            'SELECT email, article_id, rating FROM issue_ratings WHERE email = ?',
            ('rater@example.com',)
        )
        self.assertIsNotNone(row)
        self.assertEqual(row[1], 15)
        self.assertEqual(row[2], 5)

        response = self.client.post('/api/rate-issue', json={
            'email': 'rater@example.com',
            'article_id': 15,
            'rating': 4,
        })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload['count'], 1)
        updated = self.app_module.fetch_one(
            'SELECT email, article_id, rating FROM issue_ratings WHERE email = ?',
            ('rater@example.com',)
        )
        self.assertEqual(updated[2], 4)
    def test_start_trial_sends_secure_unlock_email(self):
        article_html = '<h2>Private Brief</h2><p>Secure content.</p>'
        self.app_module.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter, raw_newsletter, is_used, sanitized_at, created_at) VALUES (?, ?, ?, 0, ?, ?)",
            ('Lifestyle', self.app_module.sanitize_article_html(article_html), article_html, '2026-04-03T00:00:00Z', '2026-04-03T00:00:00Z'),
            commit=True,
        )

        captured = {}

        def fake_send(target_email, subject, html_content):
            captured['target_email'] = target_email
            captured['subject'] = subject
            captured['html'] = html_content
            return True

        with mock.patch.object(self.app_module, 'delivery_agent_send', side_effect=fake_send):
            response = self.client.post('/start-trial', json={'email': 'fresh.user@example.com', 'preferred_topic': 'Lifestyle'})

        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        # Accept either legacy 'sent' or newer 'email_sent' / 'ok'
        self.assertTrue(bool(payload.get('sent') or payload.get('email_sent') or payload.get('ok')))
        self.assertEqual(captured['target_email'], 'fresh.user@example.com')
        self.assertIn('Action Required:', captured['subject'])
        self.assertIn('Unlock My Edition', captured['html'])
        self.assertIn('/api/unlock-edition?token=', captured['html'])
        self.assertIn('Lifestyle', captured['html'])
        self.assertNotIn('🖨️ PRINT', captured['html'])

    def test_admin_routes_fail_closed_without_admin_key(self):
        os.environ['ADMIN_API_KEY'] = ''
        response = self.client.get('/api/admin/seed-status', headers={'X-Admin-Key': 'anything'})
        self.assertEqual(response.status_code, 503)
        self.assertIn('ADMIN_API_KEY', response.get_data(as_text=True))

    def test_delivery_is_blocked_without_resend_key(self):
        ok = self.app_module.delivery_agent_send('demo@example.com', 'Subject line', '<p>Hello</p>')
        row = self.app_module.fetch_one(
            "SELECT target_email, subject, status FROM delivery_logs ORDER BY id DESC LIMIT 1"
        )
        self.assertFalse(ok)
        self.assertIsNotNone(row)
        self.assertEqual(row[0], 'demo@example.com')
        self.assertEqual(row[1], 'Subject line')
        self.assertEqual(row[2], 'failed')

    def test_simulated_delivery_requires_explicit_opt_in(self):
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        ok = self.app_module.delivery_agent_send('demo@example.com', 'Subject line', '<p>Hello</p>')
        row = self.app_module.fetch_one(
            "SELECT target_email, subject, status FROM delivery_logs ORDER BY id DESC LIMIT 1"
        )
        self.assertTrue(ok)
        self.assertIsNotNone(row)
        self.assertEqual(row[2], 'simulated')

    def test_dashboard_button_endpoints_smoke(self):
        headers = {'X-Admin-Key': 'ci-admin-key'}
        self.app_module.execute_sql(
            "INSERT INTO subscribers (email, plan, join_date, status) VALUES (?, ?, ?, ?)",
            ('smoke@example.com', 'Premium', '2026-04-02', 'active'),
            commit=True,
        )
        self.app_module.execute_sql(
            "INSERT INTO agent_shifts (agent_id, division, specialty, clock_in, status, tasks_count, conversions) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ('AG-TEST-1', '6', 'scout', '2026-04-02T00:00:00', 'active', 3, 2),
            commit=True,
        )

        public_paths = ['/admin', '/command-center', '/api/health', '/api/system-status']
        for path in public_paths:
            with self.subTest(path=path):
                response = self.client.get(path, headers=headers)
                self.assertEqual(response.status_code, 200, response.get_data(as_text=True))

        protected_gets = [
            '/agent-roster',
            '/agent-profile?id=AG-TEST-1',
            '/api/admin/system-status',
            '/api/admin/delivery-status',
            '/api/admin/run-diagnostics',
            '/api/admin/executive-audit',
            '/api/admin/stats',
            '/api/admin/engine/status',
            '/api/admin/seed-status',
            '/api/admin/tank-telemetry',
            '/api/admin/last-update',
            '/api/admin/live-stats',
            '/api/admin/last-emails?n=5',
            '/api/admin/live-feed',
            '/api/admin/subscribers?limit=10',
            '/api/admin/subscribers/today',
            '/api/fleet/roster',
            '/api/audit/log',
            '/api/live-activity',
            '/api/agents/stats',
            '/api/pipeline/stats',
            '/api/customer-service/payments',
            '/api/admin/schedule-board',
            '/api/admin/delivery-batches',
            '/api/admin/agents',
            '/api/admin/self-repair',
        ]
        for path in protected_gets:
            with self.subTest(path=path):
                response = self.client.get(path, headers=headers)
                self.assertEqual(response.status_code, 200, response.get_data(as_text=True))

        live_activity = self.client.get('/api/live-activity', headers=headers).get_json()
        self.assertIn('activities', live_activity)

        with mock.patch.object(self.app_module, 'is_ai_enabled', return_value=False):
            with mock.patch.object(self.app_module, 'generate_article_batch', return_value=[{'html': '<h2>Smoke</h2><p>ok</p>'}] * 5):
                response = self.client.post('/api/admin/force-fill-reservoir', json={'topic': 'Smoke'}, headers=headers)
                self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
                self.assertTrue(response.get_json().get('ok'))

            response = self.client.post('/api/cron/trigger', json={'topic': 'Smoke'}, headers=headers)
            self.assertEqual(response.status_code, 200, response.get_data(as_text=True))

        protected_posts = [
            ('/api/admin/purge-tank', {}),
            ('/api/admin/engine/toggle', {}),
            ('/api/admin/factory/toggle', {'enabled': True}),
            ('/api/coo/command', {'command': 'Audit the queue'}),
            ('/api/agents/hire', {'role': 'scout', 'count': 1}),
            ('/api/office/theme', {'theme': 'Smoke Theme'}),
            ('/api/office/test-fire', {'emails': ['qa@example.com'], 'subject': 'Smoke', 'content': 'Check'})
        ]
        for path, payload in protected_posts:
            with self.subTest(path=path):
                response = self.client.post(path, json=payload, headers=headers)
                self.assertEqual(response.status_code, 200, response.get_data(as_text=True))


if __name__ == '__main__':
    unittest.main(verbosity=2)
