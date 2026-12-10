"""Reviews + referrals surface (James's order 2026-12-10 01:39 ET).

The gap: no customer reviews / success-story / gratitude / referral
surface existed anywhere (live routes 404; no table, route, or page
in the tree). This suite covers the lab build (reviews.py +
blueprints/reviews.py):

  RV1  a known subscriber's submission queues as PENDING, stamped
       with their SLV-C number + an SLV-RVW number, invisible to the
       public read; the touch lands on their retention timeline.
  RV2  approval is the only door to display: the public read carries
       customer number + issue + transaction — and never the email.
  RV3  rejection keeps a submission off the wall forever; bad kind /
       bad rating are refused at intake.
  RV4  an unknown email still queues (the surface is public) — it
       just carries no customer number.
  RV5  a card number pasted into a review body is redacted before
       storage (Square-Collects: digits never persist).
  RV6  a referral records names + emails ONLY (the table has no
       other personal-data columns), attaches the referrer's SLV-C,
       and lands on their timeline.
  RV7  db.py canonical schema carries both tables.
  RV8  blueprint end-to-end: page serves, submit queues, the admin
       queue demands the house key, moderation publishes, the
       referral intake records.
"""
import os
import sqlite3
import sys
import tempfile
import types
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import customer_crm as crm
import reviews as rv

# The payments industry's public test number (Visa's documented test
# PAN) — Luhn-valid by design, belongs to no one.
TEST_PAN = '4242 4242 4242 4242'


def _bare_db():
    conn = sqlite3.connect(':memory:')
    conn.execute(
        "CREATE TABLE subscribers (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " email TEXT UNIQUE, plan TEXT, status TEXT, join_date TEXT,"
        " square_customer_id TEXT)")
    conn.execute(
        "CREATE TABLE revenue_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " subscriber_id INTEGER, customer_email TEXT, amount REAL,"
        " currency TEXT DEFAULT 'USD', status TEXT, transaction_id TEXT,"
        " source TEXT, created_at TEXT)")
    conn.commit()
    return conn


def _add_sub(conn, email):
    cur = conn.execute(
        "INSERT INTO subscribers (email, plan, status, join_date)"
        " VALUES (?, 'Standard', 'active', '2026-12-01T00:00:00Z')",
        (email,))
    conn.commit()
    return cur.lastrowid


class ReviewsModuleTests(unittest.TestCase):
    def setUp(self):
        self.conn = _bare_db()

    def tearDown(self):
        self.conn.close()

    def test_rv1_known_subscriber_queues_pending_with_numbers(self):
        sid = _add_sub(self.conn, 'ada@example.com')
        out = rv.submit_review(
            self.conn, email='ada@example.com', display_name='Ada',
            kind='success_story', title='It paid for itself',
            body='The morning brief flagged the move before my broker did.',
            issue_ref='SLV-ISSUE-0007', transaction_ref='sq-tx-42',
            at='2026-12-10T06:00:00Z')
        self.assertEqual(out['status'], 'pending')
        self.assertEqual(out['review_no'], 'SLV-RVW-0001')
        self.assertEqual(out['customer_no'], 'SLV-C-000001')
        # invisible until approved
        self.assertEqual(rv.list_public_reviews(self.conn), [])
        queue = rv.list_pending_reviews(self.conn)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]['customer_no'], 'SLV-C-000001')
        # the touch is on the retention timeline
        hist = crm.customer_history(self.conn, sid)
        types_ = [e['event_type'] for e in hist['events']]
        self.assertIn('review_submitted', types_)

    def test_rv2_approval_publishes_with_numbers_never_email(self):
        _add_sub(self.conn, 'grace@example.com')
        out = rv.submit_review(
            self.conn, email='grace@example.com', display_name='Grace',
            kind='review', rating=5, body='Worth every cent.',
            issue_ref='SLV-ISSUE-0009', transaction_ref='sq-tx-77')
        self.assertEqual(
            rv.moderate_review(self.conn, out['id'], 'approve'), 'approved')
        wall = rv.list_public_reviews(self.conn)
        self.assertEqual(len(wall), 1)
        piece = wall[0]
        self.assertEqual(piece['customer_no'], 'SLV-C-000001')
        self.assertEqual(piece['issue_ref'], 'SLV-ISSUE-0009')
        self.assertEqual(piece['transaction_ref'], 'sq-tx-77')
        self.assertEqual(piece['rating'], 5)
        self.assertNotIn('email', piece)

    def test_rv3_rejection_and_intake_validation(self):
        out = rv.submit_review(self.conn, email='x@example.com',
                               body='not for the wall')
        self.assertEqual(
            rv.moderate_review(self.conn, out['id'], 'reject'), 'rejected')
        self.assertEqual(rv.list_public_reviews(self.conn), [])
        with self.assertRaises(ValueError):
            rv.submit_review(self.conn, body='ok', kind='rant')
        with self.assertRaises(ValueError):
            rv.submit_review(self.conn, body='ok', rating=9)
        with self.assertRaises(ValueError):
            rv.submit_review(self.conn, body='   ')
        with self.assertRaises(ValueError):
            rv.moderate_review(self.conn, out['id'], 'maybe')

    def test_rv4_unknown_email_queues_without_customer_number(self):
        out = rv.submit_review(self.conn, email='stranger@example.com',
                               display_name='A Reader', kind='gratitude',
                               body='Thank you for the free sample issue.')
        self.assertEqual(out['status'], 'pending')
        self.assertIsNone(out['customer_no'])
        self.assertEqual(len(rv.list_pending_reviews(self.conn)), 1)

    def test_rv5_card_number_redacted_before_storage(self):
        out = rv.submit_review(
            self.conn, email='paster@example.com',
            body=f'love it, my card {TEST_PAN} is on file already')
        row = self.conn.execute(
            "SELECT body FROM customer_reviews WHERE id = ?",
            (out['id'],)).fetchone()
        self.assertNotIn('4242', row[0])
        self.assertIn('REMOVED', row[0])

    def test_rv6_referral_names_and_emails_only(self):
        sid = _add_sub(self.conn, 'referrer@example.com')
        out = rv.submit_referral(
            self.conn, referrer_email='referrer@example.com',
            referrer_name='Rae', referred_email='friend@example.com',
            referred_name='Finn', note='he trades mornings too')
        self.assertEqual(out['referrer_customer_no'], 'SLV-C-000001')
        book = rv.list_referrals(self.conn)
        self.assertEqual(len(book), 1)
        self.assertEqual(book[0]['referred_email'], 'friend@example.com')
        cols = {r[1] for r in self.conn.execute(
            "PRAGMA table_info(referrals)")}
        self.assertEqual(cols, {
            'id', 'referrer_subscriber_id', 'referrer_customer_no',
            'referrer_name', 'referrer_email', 'referred_name',
            'referred_email', 'note', 'status', 'created_at'})
        hist = crm.customer_history(self.conn, sid)
        self.assertIn('referral_made',
                      [e['event_type'] for e in hist['events']])
        with self.assertRaises(ValueError):
            rv.submit_referral(self.conn, referrer_email='a@b.c',
                                referred_email='')


class CanonicalSchemaTests(unittest.TestCase):
    def test_rv7_db_schema_carries_reviews_tables(self):
        from db import init_schema, get_connection
        path = os.path.join(tempfile.mkdtemp(prefix='rv-schema-'), 't.db')
        init_schema(path)
        conn = get_connection(path)
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertIn('customer_reviews', tables)
            self.assertIn('referrals', tables)
        finally:
            conn.close()


class ReviewsBlueprintTests(unittest.TestCase):
    def setUp(self):
        # Stand in for app.py's helpers (production wires the real
        # ones through the same lazy import the support bp uses).
        stub = types.ModuleType('app')
        stub._check_rate_limit = lambda key: True
        stub._admin_key_valid = (
            lambda req: (req.headers.get('X-Admin-Key') or '') == 'test-key')
        self._real_app = sys.modules.get('app')
        sys.modules['app'] = stub
        self._tmpdir = tempfile.mkdtemp(prefix='rv-bp-')
        self.db_path = os.path.join(self._tmpdir, 't.db')
        os.environ['SILVIUS_DB_PATH'] = self.db_path
        from db import init_schema, get_connection
        init_schema(self.db_path)
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                "INSERT INTO subscribers (email, plan, status, join_date)"
                " VALUES ('ada@example.com', 'Standard', 'active',"
                " '2026-12-01T00:00:00Z')")
            conn.commit()
        finally:
            conn.close()
        from flask import Flask
        from blueprints.reviews import reviews_bp
        app = Flask(__name__)
        app.register_blueprint(reviews_bp)
        self.client = app.test_client()

    def tearDown(self):
        if self._real_app is not None:
            sys.modules['app'] = self._real_app
        else:
            sys.modules.pop('app', None)
        os.environ.pop('SILVIUS_DB_PATH', None)

    def test_rv8_end_to_end(self):
        page = self.client.get('/reviews')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'Refer a friend', page.data)

        sub = self.client.post('/api/reviews', json={
            'email': 'ada@example.com', 'display_name': 'Ada',
            'kind': 'review', 'rating': 5,
            'body': 'The brief is the first thing I read.',
            'issue_ref': 'SLV-ISSUE-0007'})
        self.assertEqual(sub.status_code, 200)
        self.assertEqual(sub.get_json()['review_no'], 'SLV-RVW-0001')
        self.assertEqual(self.client.get('/api/reviews').get_json()['count'], 0)

        denied = self.client.get('/api/admin/reviews')
        self.assertEqual(denied.status_code, 401)
        queue = self.client.get('/api/admin/reviews',
                                headers={'X-Admin-Key': 'test-key'})
        self.assertEqual(queue.status_code, 200)
        self.assertEqual(queue.get_json()['count'], 1)
        rid = queue.get_json()['pending'][0]['id']

        mod = self.client.post(f'/api/admin/reviews/{rid}/moderate',
                               headers={'X-Admin-Key': 'test-key'},
                               json={'action': 'approve'})
        self.assertEqual(mod.get_json()['status'], 'approved')
        wall = self.client.get('/api/reviews').get_json()
        self.assertEqual(wall['count'], 1)
        self.assertEqual(wall['reviews'][0]['customer_no'], 'SLV-C-000001')
        self.assertNotIn('email', wall['reviews'][0])

        ref = self.client.post('/api/referrals', json={
            'referrer_email': 'ada@example.com', 'referrer_name': 'Ada',
            'referred_email': 'friend@example.com',
            'referred_name': 'Finn'})
        self.assertEqual(ref.status_code, 200)
        book = self.client.get('/api/admin/referrals',
                               headers={'X-Admin-Key': 'test-key'})
        self.assertEqual(book.get_json()['count'], 1)
        self.assertEqual(
            book.get_json()['referrals'][0]['referred_email'],
            'friend@example.com')


if __name__ == '__main__':
    unittest.main()
