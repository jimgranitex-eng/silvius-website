"""
Tests for the delivery module.
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)


class TestDelivery(unittest.TestCase):
    """Test email delivery system."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        os.environ['DB_PATH'] = os.path.join(self.temp_dir.name, 'test.db')
        os.environ.pop('RESEND_API_KEY', None)
        os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)

        from db import init_schema
        init_schema()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_delivery_blocked_without_api_key(self):
        from delivery import delivery_agent_send
        ok = delivery_agent_send('test@example.com', 'Subject', '<p>Hello</p>')
        self.assertFalse(ok)

    def test_delivery_simulated_when_opt_in(self):
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        from delivery import delivery_agent_send
        ok = delivery_agent_send('test@example.com', 'Subject', '<p>Hello</p>')
        self.assertTrue(ok)

        from db import fetch_one
        row = fetch_one("SELECT status FROM delivery_logs ORDER BY id DESC LIMIT 1")
        self.assertEqual(row['status'], 'simulated')

    def test_delivery_blocked_by_kill_switch(self):
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'

        def fake_setting(key, default=None):
            if key == 'system_killed':
                return '1'
            return default

        from delivery import delivery_agent_send
        ok = delivery_agent_send('test@example.com', 'Subject', '<p>Hello</p>', get_app_setting_fn=fake_setting)
        self.assertFalse(ok)

    def test_delivery_logs_attempt(self):
        from delivery import delivery_agent_send
        delivery_agent_send('test@example.com', 'Test Subject', '<p>Body</p>')

        from db import fetch_one
        row = fetch_one("SELECT target_email, subject, status FROM delivery_logs ORDER BY id DESC LIMIT 1")
        self.assertIsNotNone(row)
        self.assertEqual(row['target_email'], 'test@example.com')
        self.assertEqual(row['subject'], 'Test Subject')


if __name__ == '__main__':
    unittest.main(verbosity=2)
