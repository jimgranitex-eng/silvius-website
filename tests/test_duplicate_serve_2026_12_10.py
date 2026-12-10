"""
CC-1 + CC-5 regression tests (Code-Equals-Content audit, 2026-12-10).

James's per-customer no-duplicates guarantee: the machine must never
SERVE the same piece twice to the SAME customer. Covers:
  A. A repeat serve of the same asset to the same recipient under a
     NEW logical send (different subject — the admin-resend shape) is
     REFUSED, and the refusal is logged as refused_duplicate_customer
     in both delivery_logs and asset_activity.
  B. A first serve of the same piece to a DIFFERENT recipient works.
  C. An identical retry of the same logical send (same recipient,
     subject and HTML — the Resend idempotency case) is NOT refused:
     the provider dedupe owns that case, and refusing it would break
     the retry, not protect the customer.
  D. Cross-path: a delivery recorded through the shared registry
     (the write app.py's choke point performs) is refused when the
     parallel delivery.py copy tries to re-serve the piece — CC-5's
     shared implementation, one record for both doors.
  E. The shared check itself: same send key passes, different send
     key refuses and names the original delivery.
"""
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

HTML = ("<p>Markets moved on the morning wire as traders weighed the "
        "latest figures from the exchange floor, with analysts noting "
        "that the pattern held across every sector desk before noon.</p>")
SUBJECT = 'Silvius Intel: Tech'


class _Base(unittest.TestCase):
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
            "INSERT INTO subscribers (email, plan, status) VALUES ('ana@example.com', 'standard', 'active')",
            commit=True)
        execute_sql(
            "INSERT INTO subscribers (email, plan, status) VALUES ('bob@example.com', 'standard', 'active')",
            commit=True)
        self.execute_sql = execute_sql

    def tearDown(self):
        os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)
        self.temp_dir.cleanup()

    def _activity(self, action):
        import sqlite3
        conn = sqlite3.connect(os.environ['DB_PATH'])
        try:
            return conn.execute(
                "SELECT asset_id, subscriber, delivery_log_id FROM asset_activity WHERE action = ?",
                (action,)).fetchall()
        finally:
            conn.close()


class TestDuplicateServeRefusal(_Base):
    def test_repeat_serve_same_customer_refused(self):
        from delivery import delivery_agent_send
        self.assertTrue(delivery_agent_send('ana@example.com', SUBJECT, HTML))
        # A NEW logical send of the same piece (admin-resend shape:
        # same content, new subject) must be refused for this customer.
        self.assertFalse(delivery_agent_send(
            'ana@example.com', SUBJECT + ' (resend)', HTML))
        refusals = self._activity('refused_duplicate_customer')
        self.assertEqual(len(refusals), 1)
        self.assertEqual(refusals[0][1], 'ana@example.com')
        # The refusal is also a delivery_logs row in the refusal family.
        import sqlite3
        conn = sqlite3.connect(os.environ['DB_PATH'])
        try:
            rows = conn.execute(
                "SELECT provider_response FROM delivery_logs WHERE status = 'refused_duplicate_customer'"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertIn('asset=SLV-A-', rows[0][0])
        self.assertIn('prior_delivery_log_id=', rows[0][0])

    def test_first_serve_other_customer_still_works(self):
        from delivery import delivery_agent_send
        self.assertTrue(delivery_agent_send('ana@example.com', SUBJECT, HTML))
        self.assertTrue(delivery_agent_send('bob@example.com', SUBJECT, HTML))
        self.assertEqual(self._activity('refused_duplicate_customer'), [])

    def test_identical_retry_not_refused(self):
        from delivery import delivery_agent_send
        self.assertTrue(delivery_agent_send('ana@example.com', SUBJECT, HTML))
        # Byte-identical retry of the same logical send: passes (the
        # provider's idempotency dedupe owns the double-delivery risk).
        self.assertTrue(delivery_agent_send('ana@example.com', SUBJECT, HTML))
        self.assertEqual(self._activity('refused_duplicate_customer'), [])

    def test_cross_path_record_blocks_parallel_copy(self):
        # A delivery recorded the way app.py's choke point records it
        # (shared registry write) must block delivery.py's copy.
        import asset_registry as ar
        from db import get_connection
        conn = get_connection()
        try:
            ok, reason, asset_id = ar.gate_for_send(conn, SUBJECT, HTML)
            self.assertTrue(ok, reason)
            key = ar.logical_send_key('ana@example.com', 'Another Subject', HTML)
            ar.record_delivery(conn, asset_id, subscriber='ana@example.com',
                               delivery_log_id=999, actor='delivery',
                               send_key=key)
        finally:
            conn.close()
        from delivery import delivery_agent_send
        self.assertFalse(delivery_agent_send('ana@example.com', SUBJECT, HTML))
        refusals = self._activity('refused_duplicate_customer')
        self.assertEqual(len(refusals), 1)
        self.assertEqual(refusals[0][2], 999)  # names the original delivery


class TestSharedCheck(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'unit.db')
        import sqlite3
        self.conn = sqlite3.connect(self.db_path)
        import asset_registry as ar
        ar.ensure_tables(self.conn)
        reg = ar.register_asset(
            self.conn, kind='issue', title='T', text_html=HTML,
            image_ref=None, source_kind='house-synthesis',
            source_ref='test', actor='test')
        self.asset_id = reg['asset_id']
        self.ar = ar

    def tearDown(self):
        self.conn.close()
        self.temp_dir.cleanup()

    def test_same_key_retry_passes_different_key_refuses(self):
        ar = self.ar
        key = ar.logical_send_key('ana@example.com', SUBJECT, HTML)
        ar.record_delivery(self.conn, self.asset_id,
                           subscriber='ana@example.com', delivery_log_id=7,
                           send_key=key)
        # Identical retry: same key -> allowed.
        self.assertIsNone(ar.duplicate_serve_check(
            self.conn, self.asset_id, 'ana@example.com', send_key=key))
        # New serve: different key -> refused, prior named.
        other = ar.logical_send_key('ana@example.com', SUBJECT + ' (resend)', HTML)
        prior = ar.duplicate_serve_check(
            self.conn, self.asset_id, 'ana@example.com', send_key=other)
        self.assertIsNotNone(prior)
        self.assertEqual(prior['delivery_log_id'], 7)
        # A different customer is untouched by ana's record.
        self.assertIsNone(ar.duplicate_serve_check(
            self.conn, self.asset_id, 'bob@example.com', send_key=other))


if __name__ == '__main__':
    unittest.main()
