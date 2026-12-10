"""
The likeness line (T360-3 — James's ruling, 2026-12-10 02:02 ET).

Two pieces 90% alike or more ARE the same letter. Covers:
  A. A second piece >= 0.90 alike (shingle Jaccard, the house scan)
     to one the SAME customer already received is REFUSED, logged
     distinctly as refused_alike_customer naming the alike prior
     delivery and the similarity score.
  B. The alike piece still serves to a DIFFERENT customer.
  C. A below-line piece (~0.82 alike) still serves to the same
     customer — the line is 0.90, not lower.
  D. The CC-1 identical leg is unchanged and fires first: an
     identical repeat is a refused_duplicate_customer, and an
     identical retry under the same logical-send key still passes.
  E. End-to-end through delivery.py's send path (one of the two
     doors the check is wired into; app.py runs the same function).
  F. Registry marking: the >= 0.90 same-product clusters over the
     registry's distinct texts are computed and recorded in
     asset_text_clusters; below-line and unrelated texts stay
     unmarked.
"""
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import asset_registry as ar


def _words(prefix, n=104):
    return ["%s%03d" % (prefix, i) for i in range(n)]


def _html(words):
    return "<p>" + " ".join(words) + "</p>"


_BASE = _words("w")
_ALIKE = list(_BASE)
_ALIKE[52] = "changedword"            # 1 word -> ~0.905 shingle Jaccard
_BELOW = list(_BASE)
_BELOW[26] = "otherword"
_BELOW[78] = "thirdword"              # 2 words -> ~0.818 shingle Jaccard
_UNRELATED = _words("x")

BASE_HTML = _html(_BASE)
ALIKE_HTML = _html(_ALIKE)
BELOW_HTML = _html(_BELOW)
UNRELATED_HTML = _html(_UNRELATED)
SUBJECT = 'Silvius Intel: Tech'


def _jac(html_a, html_b):
    return ar.shingle_jaccard(ar.text_scan(html_a)["shingles"],
                              ar.text_scan(html_b)["shingles"])


class _RegistryBase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        import sqlite3
        self.conn = sqlite3.connect(os.path.join(self.temp_dir.name, 'unit.db'))
        ar.ensure_tables(self.conn)

    def tearDown(self):
        self.conn.close()
        self.temp_dir.cleanup()

    def _register(self, html, title):
        reg = ar.register_asset(
            self.conn, kind='issue', title=title, text_html=html,
            image_ref=None, source_kind='house-synthesis',
            source_ref='test', actor='test')
        return reg['asset_id']

    def _activity(self, action):
        return self.conn.execute(
            "SELECT asset_id, subscriber, counterparty_asset_id, detail"
            " FROM asset_activity WHERE action = ?", (action,)).fetchall()


class TestAlikeServeCheck(_RegistryBase):
    def setUp(self):
        super().setUp()
        # Precondition: the fixtures really sit in the bands claimed.
        self.assertGreaterEqual(_jac(BASE_HTML, ALIKE_HTML), 0.90)
        self.assertLess(_jac(BASE_HTML, ALIKE_HTML), 0.98)
        self.assertGreaterEqual(_jac(BASE_HTML, BELOW_HTML), 0.75)
        self.assertLess(_jac(BASE_HTML, BELOW_HTML), 0.90)
        self.base_id = self._register(BASE_HTML, 'Base')
        self.alike_id = self._register(ALIKE_HTML, 'Alike')
        self.below_id = self._register(BELOW_HTML, 'Below')
        self.key = ar.logical_send_key('ana@example.com', SUBJECT, BASE_HTML)
        ar.record_delivery(self.conn, self.base_id,
                           subscriber='ana@example.com', delivery_log_id=7,
                           send_key=self.key)

    def test_alike_second_piece_refused(self):
        other_key = ar.logical_send_key('ana@example.com', SUBJECT, ALIKE_HTML)
        prior = ar.duplicate_serve_check(
            self.conn, self.alike_id, 'ana@example.com', send_key=other_key)
        self.assertIsNotNone(prior)
        self.assertEqual(prior['refusal_kind'], 'alike')
        self.assertEqual(prior['alike_asset_id'], self.base_id)
        self.assertGreaterEqual(prior['similarity'], 0.90)
        self.assertEqual(prior['delivery_log_id'], 7)
        rows = self._activity('refused_alike_customer')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], self.alike_id)          # candidate asset
        self.assertEqual(rows[0][1], 'ana@example.com')
        self.assertEqual(rows[0][2], self.base_id)           # counterparty
        self.assertIn('Jaccard', rows[0][3])                 # score is named

    def test_alike_to_different_customer_serves(self):
        self.assertIsNone(ar.duplicate_serve_check(
            self.conn, self.alike_id, 'bob@example.com',
            send_key=ar.logical_send_key('bob@example.com', SUBJECT, ALIKE_HTML)))
        self.assertEqual(self._activity('refused_alike_customer'), [])

    def test_below_line_still_serves_same_customer(self):
        self.assertIsNone(ar.duplicate_serve_check(
            self.conn, self.below_id, 'ana@example.com',
            send_key=ar.logical_send_key('ana@example.com', SUBJECT, BELOW_HTML)))
        self.assertEqual(self._activity('refused_alike_customer'), [])

    def test_identical_leg_unchanged(self):
        # Same-key retry of the identical piece: passes, no alike row.
        self.assertIsNone(ar.duplicate_serve_check(
            self.conn, self.base_id, 'ana@example.com', send_key=self.key))
        # New logical send of the identical piece: the CC-1 refusal,
        # not the alike one.
        prior = ar.duplicate_serve_check(
            self.conn, self.base_id, 'ana@example.com',
            send_key=ar.logical_send_key('ana@example.com', SUBJECT + ' (resend)', BASE_HTML))
        self.assertIsNotNone(prior)
        self.assertNotEqual(prior.get('refusal_kind'), 'alike')
        self.assertEqual(len(self._activity('refused_duplicate_customer')), 1)
        self.assertEqual(self._activity('refused_alike_customer'), [])


class TestClusterMarking(_RegistryBase):
    def test_clusters_computed_and_marked(self):
        base_id = self._register(BASE_HTML, 'Base')
        self._register(ALIKE_HTML, 'Alike')
        self._register(BELOW_HTML, 'Below')
        self._register(UNRELATED_HTML, 'Unrelated')
        stats = ar.compute_text_clusters(self.conn)
        self.assertEqual(stats['distinct_texts'], 4)
        self.assertEqual(stats['pairs'], 1)
        self.assertEqual(stats['clustered_texts'], 2)
        self.assertEqual(stats['clusters'], 1)
        out = ar.mark_alike_clusters(self.conn)
        self.assertEqual(out['clusters'], 1)
        rows = self.conn.execute(
            "SELECT text_key, cluster_id, cluster_size FROM asset_text_clusters"
        ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual({r[1] for r in rows}, {'SLV-CLU-000001'})
        self.assertEqual({r[2] for r in rows}, {2})
        base_key = ar.get_asset(self.conn, base_id)['text_key']
        self.assertEqual(ar.cluster_id_for_text(self.conn, base_key),
                         'SLV-CLU-000001')
        below_key = ar.text_scan(BELOW_HTML)['key']
        self.assertIsNone(ar.cluster_id_for_text(self.conn, below_key))


class TestAlikeEndToEnd(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        os.environ['DB_PATH'] = os.path.join(self.temp_dir.name, 'test.db')
        os.environ.pop('RESEND_API_KEY', None)
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        import db
        db.DB_PATH = os.environ['DB_PATH']
        from db import init_schema, execute_sql
        init_schema()
        execute_sql(
            "INSERT INTO subscribers (email, plan, status) VALUES ('ana@example.com', 'standard', 'active')",
            commit=True)
        execute_sql(
            "INSERT INTO subscribers (email, plan, status) VALUES ('bob@example.com', 'standard', 'active')",
            commit=True)

    def tearDown(self):
        os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)
        self.temp_dir.cleanup()

    def test_alike_serve_refused_through_send_path(self):
        from delivery import delivery_agent_send
        self.assertTrue(delivery_agent_send('ana@example.com', SUBJECT, BASE_HTML))
        # The alike piece to the same customer: refused at the door.
        self.assertFalse(delivery_agent_send(
            'ana@example.com', 'Silvius Intel: Markets', ALIKE_HTML))
        import sqlite3
        conn = sqlite3.connect(os.environ['DB_PATH'])
        try:
            rows = conn.execute(
                "SELECT subscriber FROM asset_activity WHERE action = 'refused_alike_customer'"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [('ana@example.com',)])
        # The same alike piece to a different customer still serves.
        self.assertTrue(delivery_agent_send(
            'bob@example.com', 'Silvius Intel: Markets', ALIKE_HTML))


if __name__ == '__main__':
    unittest.main()
