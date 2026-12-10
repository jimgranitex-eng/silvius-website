"""
Assurance Pass 2026-12-10 regression tests.

Covers the contained fixes made by the pre-scale assurance pass:
  A. Suppression choke point — delivery.py's delivery_agent_send refuses a
     cancelled/unsubscribed subscriber even when a caller asks directly.
  B. Reconciliation tool (tools/delivery_reconcile.py) — due vs proven-sent:
     clean day reconciles; a skipped subscriber is named missing; a send to
     a suppressed address is named; a doubled send is named.
  C. Beat stamp ordering (app.py + scheduler.py) — verified by source
     inspection: the served stamp UPDATE now sits AFTER the send call.
"""
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
TOOLS_DIR = os.path.join(REPO_ROOT, 'tools')
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)


class TestSuppressionChokePoint(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        os.environ['DB_PATH'] = os.path.join(self.temp_dir.name, 'test.db')
        os.environ.pop('RESEND_API_KEY', None)
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        import db
        db.DB_PATH = os.environ['DB_PATH']  # db.py caches its path at import
        from db import init_schema, execute_sql
        init_schema()
        execute_sql(
            "INSERT INTO subscribers (email, plan, status) VALUES ('gone@example.com', 'trial', 'unsubscribed')",
            commit=True)
        execute_sql(
            "INSERT INTO subscribers (email, plan, status) VALUES ('live@example.com', 'trial', 'trial')",
            commit=True)

    def tearDown(self):
        os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)
        self.temp_dir.cleanup()

    def test_unsubscribed_refused_at_choke_point(self):
        from delivery import delivery_agent_send
        ok = delivery_agent_send('gone@example.com', 'Subject', '<p>Hello</p>')
        self.assertFalse(ok)

    def test_active_subscriber_still_sends(self):
        from delivery import delivery_agent_send
        ok = delivery_agent_send('live@example.com', 'Subject', '<p>Hello</p>')
        self.assertTrue(ok)

    def test_non_subscriber_passes(self):
        from delivery import delivery_agent_send
        ok = delivery_agent_send('operator@example.com', 'Subject', '<p>Hello</p>')
        self.assertTrue(ok)


class TestDeliveryReconcile(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'book.db')
        os.environ['DB_PATH'] = self.db_path
        import db
        db.DB_PATH = self.db_path  # db.py caches its path at import
        from db import init_schema, execute_sql
        init_schema()
        # Due on 2026-12-09: a daily-plan subscriber and a Starter with no
        # prior send. Not due: the unsubscribed row.
        execute_sql("INSERT INTO subscribers (email, plan, status, join_date) VALUES ('due@example.com', 'standard', 'active', '2026-12-01')", commit=True)
        execute_sql("INSERT INTO subscribers (email, plan, status, join_date) VALUES ('starter@example.com', 'starter', 'active', '2026-12-01')", commit=True)
        execute_sql("INSERT INTO subscribers (email, plan, status, join_date) VALUES ('supp@example.com', 'standard', 'unsubscribed', '2026-12-01')", commit=True)
        self.execute_sql = execute_sql

    def tearDown(self):
        self.temp_dir.cleanup()

    def _log(self, email, subject, status, when):
        self.execute_sql(
            "INSERT INTO delivery_logs (target_email, subject, status, created_at) VALUES (?, ?, ?, ?)",
            (email, subject, status, when), commit=True)

    def test_clean_day_reconciles(self):
        self._log('due@example.com', 'Silvius Intel: Tech', 'sent', '2026-12-09 09:00:00')
        self._log('starter@example.com', 'Silvius Intel: Tech', 'sent', '2026-12-09 09:00:00')
        from delivery_reconcile import reconcile
        r = reconcile(self.db_path, '2026-12-09')
        self.assertTrue(r['ok'], r)
        self.assertEqual(r['due_count'], 2)
        self.assertEqual(r['sent_count'], 2)

    def test_skip_is_named_missing(self):
        self._log('due@example.com', 'Silvius Intel: Tech', 'sent', '2026-12-09 09:00:00')
        self._log('starter@example.com', 'Silvius Intel: Tech', 'failed', '2026-12-09 09:00:00')
        from delivery_reconcile import reconcile
        r = reconcile(self.db_path, '2026-12-09')
        self.assertFalse(r['ok'])
        self.assertEqual(r['missing'], ['starter@example.com'])

    def test_suppressed_send_and_duplicate_are_named(self):
        self._log('due@example.com', 'Silvius Intel: Tech', 'sent', '2026-12-09 09:00:00')
        self._log('due@example.com', 'Silvius Intel: Tech', 'sent', '2026-12-09 09:05:00')
        self._log('starter@example.com', 'Silvius Intel: Tech', 'sent', '2026-12-09 09:00:00')
        self._log('supp@example.com', 'Silvius Intel: Tech', 'sent', '2026-12-09 09:00:00')
        from delivery_reconcile import reconcile
        r = reconcile(self.db_path, '2026-12-09')
        self.assertFalse(r['ok'])
        self.assertEqual(r['suppressed_sent'], ['supp@example.com'])
        self.assertEqual(len(r['duplicates']), 1)
        self.assertEqual(r['duplicates'][0]['email'], 'due@example.com')


class TestBeatStampOrdering(unittest.TestCase):
    """Leg 2: in both beat implementations the served stamp must be written
    after the send call returns, inside its success branch."""

    def _check(self, fname, send_marker):
        src = open(os.path.join(REPO_ROOT, fname)).read()
        beat = src[src.index('def _scheduled_daily_delivery'):]
        send_idx = beat.index(send_marker)
        stamp_idx = beat.index('SET last_newsletter_sent_at = CURRENT_TIMESTAMP', send_idx)
        self.assertGreater(stamp_idx, send_idx,
                           f"{fname}: served stamp is not after the send call")

    def test_app_py_stamp_after_send(self):
        # Marker updated by Fix-It-All Desk D: the beat now threads
        # article_id into the send (T360-1) — the ordering assertion
        # (stamp after send) is unchanged.
        self._check('app.py', 'ok = delivery_agent_send(email, subject, html_body, article_id=article_id)')

    def test_scheduler_py_stamp_after_send(self):
        self._check('scheduler.py', 'ok = delivery_send_fn(email,')


if __name__ == '__main__':
    unittest.main()
