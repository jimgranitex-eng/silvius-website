"""
Household rule tests (James's 360 order, 2026-12-10).

The rule: people in the same house do NOT receive the same
newsletter by default; the only override is the household's
explicit request, recorded with its reference. Covers:
  A. Same-mailbox pair (plus-tag variant of one inbox): the second
     address is refused the piece the first was served —
     refused_duplicate_household in asset_activity + delivery_logs.
  B. The explicit-request override: shared_ok set WITH a reference
     lets the second serve through; setting it WITHOUT a reference
     is refused by the module itself.
  C. A support-linked household (two unrelated addresses bound by
     the desk): the second member is refused the same piece.
  D. Unrelated customers are untouched: a different household's
     first serve of the same piece still works.
  E. Unit level: mailbox normalisation; surname candidates are
     surfaced for review but bind NOTHING (no household, no
     refusal) until a link is recorded.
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
        for em in ('joe@gmail.com', 'joe+silvius@gmail.com',
                   'sam@example.org', 'pat@example.org',
                   'ana@example.com', 'bob@example.com'):
            execute_sql(
                "INSERT INTO subscribers (email, plan, status) VALUES (?, 'standard', 'active')",
                (em,), commit=True)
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

    def _conn(self):
        from db import get_connection
        return get_connection()


class TestSameMailboxHousehold(_Base):
    def test_second_address_same_mailbox_refused(self):
        from delivery import delivery_agent_send
        self.assertTrue(delivery_agent_send('joe@gmail.com', SUBJECT, HTML))
        # joe+silvius@gmail.com is the SAME inbox — same household.
        # CC-1 passes (a different subscriber string); the household
        # rule must refuse.
        self.assertFalse(delivery_agent_send(
            'joe+silvius@gmail.com', SUBJECT, HTML))
        refusals = self._activity('refused_duplicate_household')
        self.assertEqual(len(refusals), 1)
        self.assertEqual(refusals[0][1], 'joe+silvius@gmail.com')
        import sqlite3
        conn = sqlite3.connect(os.environ['DB_PATH'])
        try:
            rows = conn.execute(
                "SELECT provider_response FROM delivery_logs WHERE status = 'refused_duplicate_household'"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertIn('household=mbx:joe@gmail.com', rows[0][0])
        self.assertIn('member=joe@gmail.com', rows[0][0])

    def test_explicit_request_override_allows(self):
        import household as hh
        conn = self._conn()
        try:
            key = hh.household_key_for(conn, 'joe@gmail.com')
            self.assertEqual(key, 'mbx:joe@gmail.com')
            # No reference, no override — the module refuses the
            # assumption James banned.
            with self.assertRaises(ValueError):
                hh.set_shared_ok(conn, key, ok=True, ref=None)
            hh.set_shared_ok(conn, key, ok=True,
                             ref='support ticket #SIL-000123 — customer email 2026-12-10')
        finally:
            conn.close()
        from delivery import delivery_agent_send
        self.assertTrue(delivery_agent_send('joe@gmail.com', SUBJECT, HTML))
        self.assertTrue(delivery_agent_send(
            'joe+silvius@gmail.com', SUBJECT, HTML))
        self.assertEqual(self._activity('refused_duplicate_household'), [])


class TestSupportLinkedHousehold(_Base):
    def test_linked_pair_refused_until_override(self):
        import household as hh
        conn = self._conn()
        try:
            key = hh.link_household(
                conn, ['sam@example.org', 'pat@example.org'],
                basis='support-link', ref='ticket #SIL-000077')
            self.assertTrue(key.startswith('grp:'))
        finally:
            conn.close()
        from delivery import delivery_agent_send
        self.assertTrue(delivery_agent_send('sam@example.org', SUBJECT, HTML))
        self.assertFalse(delivery_agent_send('pat@example.org', SUBJECT, HTML))
        refusals = self._activity('refused_duplicate_household')
        self.assertEqual(len(refusals), 1)
        self.assertEqual(refusals[0][1], 'pat@example.org')

    def test_unrelated_customers_untouched(self):
        from delivery import delivery_agent_send
        self.assertTrue(delivery_agent_send('ana@example.com', SUBJECT, HTML))
        self.assertTrue(delivery_agent_send('bob@example.com', SUBJECT, HTML))
        self.assertEqual(self._activity('refused_duplicate_household'), [])


class TestUnits(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'unit.db')
        import sqlite3
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute(
            "CREATE TABLE subscribers (id INTEGER PRIMARY KEY, email TEXT)")
        import household as hh
        hh.ensure_tables(self.conn)
        self.hh = hh

    def tearDown(self):
        self.conn.close()
        self.temp_dir.cleanup()

    def test_mailbox_key_normalisation(self):
        hh = self.hh
        self.assertEqual(hh.mailbox_key('Joe.Smith+news@Gmail.com'),
                         'joesmith@gmail.com')
        self.assertEqual(hh.mailbox_key('joesmith@googlemail.com'),
                         'joesmith@gmail.com')
        self.assertEqual(hh.mailbox_key('joe+tag@example.com'),
                         'joe@example.com')
        self.assertEqual(hh.mailbox_key('joe.smith@example.com'),
                         'joe.smith@example.com')  # dots kept off-Gmail

    def test_surname_candidates_surface_but_bind_nothing(self):
        hh = self.hh
        for em in ('joe.smith@example.com', 'sam.smith@example.com',
                   'ana@example.com'):
            self.conn.execute(
                "INSERT INTO subscribers (email) VALUES (?)", (em,))
        self.conn.commit()
        cands = hh.candidate_households(self.conn)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]['surname'], 'smith')
        self.assertEqual(sorted(cands[0]['emails']),
                         ['joe.smith@example.com', 'sam.smith@example.com'])
        # A suspicion is not a household: no key, no members.
        self.assertIsNone(hh.household_key_for(self.conn, 'joe.smith@example.com'))
        self.assertEqual(hh.household_members_for(self.conn, 'joe.smith@example.com'), [])


if __name__ == '__main__':
    unittest.main()
