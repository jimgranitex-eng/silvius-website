"""
Fix 2 (2026-12-11) — Spanish welcome rights coverage + the post-send
raw-500.

Evidence: CUSTOMER-JOURNEY-REWALK-2026-12-10.md, final-leg addendum.
The English path closed FIXED-CONFIRMED; two remainders:

FIX A — the ES welcome refused at the asset gate. The boot seed
carried only the 54 Unsplash records + the barred class; the
reservoir stock's own hero photographs are house images
(static/hero/*.webp, the Q-983 house-owned class) and NONE of them
were on a fresh book's record, so any claim landing on such a piece
refused. Two-part fix:
 (1) asset_rights_seed.json widened with every photograph the stock
     actually uses, each verified against its provenance class:
     43 house-image records (all verified present in the lab book's
     Q-983 record). The stock's only Unsplash photo was already
     recorded — no new Unsplash records were needed, and no
     unverifiable photo was recorded.
 (2) claim-time preference (reservoir_policy.claim_one's
     rights_ok_fn, wired in app.py's claims): prefer a piece whose
     photographs are ALL on the record; fall back to the gate's
     honest refusal only when no covered piece exists.

FIX B — one live signup answered the framework's raw 500 page after
its welcome had sent. Reproduced in the lab: an exception raised
INSIDE the 500 handler propagates out of the Flask app entirely,
and the WSGI server serves its default page. Contributing defects
fixed: the generic handle_500 registration shadowed Finding 6's
_friendly_500 (now it delegates — one handler of record), the one
bare _fire_monitoring_alert call in the signup error path is
guarded, and a WSGI shield (_FriendlyAnswerShield) answers from
literal strings when anything escapes the app, so the signup route
cannot meet the framework page even if every inner defence fails.
"""
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix='fix2-')
_DB = os.path.join(_TMP, 'fix2.db')
_SEED_PATH = os.path.join(REPO_ROOT, 'asset_rights_seed.json')

with open(_SEED_PATH, encoding='utf-8') as _fh:
    _SEED = json.load(_fh)
_EXPECTED_TOTAL = len(_SEED.get('rights', [])) + len(_SEED.get('barred', []))
_EXPECTED_BY_KIND = {}
for _e in _SEED.get('rights', []):
    _EXPECTED_BY_KIND[_e['kind']] = _EXPECTED_BY_KIND.get(_e['kind'], 0) + 1
_HOUSE_PATHS = sorted(e['ref_key'] for e in _SEED.get('rights', [])
                      if e.get('kind') == 'house-image')

_UNSP_RECORDED = ('https://images.unsplash.com/'
                  'photo-1451187580459-43490279c0fa'
                  '?auto=format&fit=crop&w=1200&q=80')
_UNSP_UNRECORDED = ('https://images.unsplash.com/'
                    'photo-1999999999999-abcdefabcdef'
                    '?auto=format&fit=crop&w=1200&q=80')
_EXTERNAL_IMG = 'https://cdn.publisher-example.com/lead-photo.jpg'
_ABS_HOUSE_IMG = 'https://silvius.world/static/hero/detail-culinary.webp'
_REL_HOUSE_IMG = 'static/hero/hero-culinary.webp'


def _boot(db_path):
    os.environ['DB_PATH'] = db_path
    os.environ['SILVIUS_DB_PATH'] = db_path
    os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
    os.environ['SKIP_INIT_SEED'] = '1'
    import db as db_module
    importlib.reload(db_module)
    import app as app_module
    importlib.reload(app_module)
    return app_module


def _piece(app_module, topic, language, marker, img_src=None):
    img = f'<img src="{img_src}">' if img_src else ''
    body = (img + f'<p>{marker} — a full banked briefing about '
            f'{topic}, written for the rights-widening acceptance '
            f'suite, with enough plain prose to stand as a letter '
            f'body on its own. {marker} closes the piece.</p>')
    app_module.execute_sql(
        "INSERT INTO content_reservoir "
        "(niche_topic, finished_newsletter, is_used, language, "
        "created_at) VALUES (?, ?, 0, ?, CURRENT_TIMESTAMP)",
        (topic, body, language), commit=True)
    row = app_module.fetch_one(
        "SELECT id FROM content_reservoir WHERE finished_newsletter = ?",
        (body,))
    return row['id']


class _Fix2Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app_module = _boot(_DB)
        cls.client = cls.app_module.app.test_client()
        # Force the banked-claim path: no generation in the suite.
        cls._orig_seed = cls.app_module.seed_reservoir_if_empty
        cls.app_module.seed_reservoir_if_empty = lambda topic: False

    @classmethod
    def tearDownClass(cls):
        cls.app_module.seed_reservoir_if_empty = cls._orig_seed

    def _signup(self, email, topic, language):
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        try:
            return self.client.post('/start-trial', json={
                'email': email, 'topic': topic, 'language': language})
        finally:
            os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)

    def _refusals(self, email):
        return self.app_module.fetch_one(
            "SELECT COUNT(*) AS n FROM delivery_logs "
            "WHERE target_email = ? AND status = 'refused_asset_gate'",
            (email,))['n']

    def _sent(self, email):
        row = self.app_module.fetch_one(
            "SELECT status FROM delivery_logs "
            "WHERE target_email = ? AND status = 'simulated' "
            "ORDER BY id DESC LIMIT 1", (email,))
        return row is not None


class TestWidenedSeedAndSpanishWelcome(_Fix2Base):
    """Fix A acceptance."""

    def test_1_boot_loads_the_widened_record(self):
        conn = sqlite3.connect(_DB)
        try:
            rows = conn.execute(
                "SELECT ref_key, kind FROM asset_rights").fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), _EXPECTED_TOTAL)
        by_kind = {}
        for _ref, kind in rows:
            by_kind[kind] = by_kind.get(kind, 0) + 1
        for kind, n in _EXPECTED_BY_KIND.items():
            self.assertEqual(by_kind.get(kind), n, kind)
        self.assertEqual(by_kind.get('house-image'), 43)
        keys = {r[0] for r in rows}
        for p in _HOUSE_PATHS:
            self.assertIn(p, keys)
        # Idempotence: two more boot convergences change nothing.
        before = sorted(rows)
        self.app_module.ensure_basic_tables()
        self.app_module.ensure_basic_tables()
        conn = sqlite3.connect(_DB)
        try:
            after = sorted(conn.execute(
                "SELECT ref_key, kind FROM asset_rights").fetchall())
        finally:
            conn.close()
        self.assertEqual(before, after)

    def test_2_es_piece_with_house_hero_now_sends(self):
        _piece(self.app_module, 'Culinary Arts & Recipes', 'es',
               'FIX2-ES-HOUSE-HERO', img_src=_REL_HOUSE_IMG)
        resp = self._signup('fix2-es-house@example.com',
                            'Culinary Arts & Recipes', 'es')
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        self.assertTrue(resp.get_json().get('ok'))
        self.assertTrue(self._sent('fix2-es-house@example.com'))
        self.assertEqual(self._refusals('fix2-es-house@example.com'), 0)

    def test_3_same_piece_refused_without_the_house_records(self):
        # Control: strip the house records (the pre-widening state)
        # and the identical claim shape refuses honestly again; then
        # restore the record from the seed file.
        import asset_registry as ar
        from db import get_connection
        conn = get_connection()
        try:
            conn.execute("DELETE FROM asset_rights "
                         "WHERE kind = 'house-image'")
            conn.commit()
        finally:
            conn.close()
        try:
            _piece(self.app_module, 'Culinary Arts & Recipes', 'es',
                   'FIX2-ES-HOUSE-CONTROL', img_src=_REL_HOUSE_IMG)
            resp = self._signup('fix2-es-control@example.com',
                                'Culinary Arts & Recipes', 'es')
            self.assertEqual(resp.status_code, 503,
                             resp.get_data(as_text=True))
            self.assertEqual(
                resp.get_json().get('error'), 'welcome_send_failed')
            self.assertGreaterEqual(
                self._refusals('fix2-es-control@example.com'), 1)
        finally:
            conn = get_connection()
            try:
                ar.seed_rights_from_seed_file(conn)
            finally:
                conn.close()

    def test_4_claim_prefers_the_covered_sibling(self):
        covered_id = _piece(
            self.app_module, 'Culinary Arts & Recipes', 'es',
            'FIX2-ES-COVERED-OLDER', img_src=_UNSP_RECORDED)
        uncovered_id = _piece(
            self.app_module, 'Culinary Arts & Recipes', 'es',
            'FIX2-ES-UNCOVERED-NEWER', img_src=_ABS_HOUSE_IMG)
        self.assertGreater(uncovered_id, covered_id)
        resp = self._signup('fix2-es-prefer@example.com',
                            'Culinary Arts & Recipes', 'es')
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        self.assertTrue(self._sent('fix2-es-prefer@example.com'))
        used = {r['id']: r['is_used'] for r in self.app_module.execute_sql(
            "SELECT id, is_used FROM content_reservoir WHERE id IN (?, ?)",
            (covered_id, uncovered_id)) or []}
        # execute_sql may not return rows on this helper; fall back
        # to fetch_one per row.
        if not used:
            for rid in (covered_id, uncovered_id):
                r = self.app_module.fetch_one(
                    "SELECT is_used FROM content_reservoir WHERE id = ?",
                    (rid,))
                used[rid] = r['is_used']
        self.assertEqual(used[covered_id], 1)
        self.assertEqual(used[uncovered_id], 0)

    def test_5_outside_photos_still_refused(self):
        _piece(self.app_module, 'Market Intelligence', 'es',
               'FIX2-ES-EXTERNAL', img_src=_EXTERNAL_IMG)
        resp = self._signup('fix2-es-external@example.com',
                            'Market Intelligence', 'es')
        self.assertEqual(resp.status_code, 503,
                         resp.get_data(as_text=True))
        self.assertEqual(resp.get_json().get('error'),
                         'welcome_send_failed')
        self.assertGreaterEqual(
            self._refusals('fix2-es-external@example.com'), 1)

        _piece(self.app_module, 'General', 'es',
               'FIX2-ES-UNRECORDED-UNSPASH', img_src=_UNSP_UNRECORDED)
        resp = self._signup('fix2-es-unrecorded@example.com',
                            'General', 'es')
        self.assertEqual(resp.status_code, 503,
                         resp.get_data(as_text=True))
        self.assertGreaterEqual(
            self._refusals('fix2-es-unrecorded@example.com'), 1)
        row = self.app_module.fetch_one(
            "SELECT provider_response FROM delivery_logs "
            "WHERE target_email = 'fix2-es-unrecorded@example.com' "
            "AND status = 'refused_asset_gate' "
            "ORDER BY id DESC LIMIT 1")
        self.assertIn('not on the rights record',
                      row['provider_response'] or '')

    def test_6_en_path_unchanged(self):
        _piece(self.app_module, 'Culinary Arts & Recipes', 'en',
               'FIX2-EN-HOUSE-HERO', img_src=_REL_HOUSE_IMG)
        resp = self._signup('fix2-en-house@example.com',
                            'Culinary Arts & Recipes', 'en')
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        self.assertTrue(self._sent('fix2-en-house@example.com'))
        self.assertEqual(self._refusals('fix2-en-house@example.com'), 0)


class TestSignupAnswerShield(_Fix2Base):
    """Fix B acceptance: the signup route never answers with the
    framework's default page."""

    _WERKZEUG_MARK = 'The server encountered an internal error'

    def test_1_the_500_handler_of_record_is_the_friendly_one(self):
        with self.app_module.app.test_request_context('/start-trial'):
            resp = self.app_module.handle_500(
                Exception('acceptance probe'))
            if isinstance(resp, tuple):
                resp = resp[0]
            body = resp.get_data(as_text=True)
        self.assertIn('server_error', body)
        self.assertNotIn(self._WERKZEUG_MARK, body)

    def test_2_handler_failure_cannot_reach_the_customer(self):
        m = self.app_module
        orig_impl = m._start_trial_impl
        orig_jsonify = m.jsonify
        spec = m.app.error_handler_spec[None][500]
        orig_handlers = dict(spec)

        def _boom(*a, **k):
            raise RuntimeError('sabotaged for the acceptance test')

        try:
            # Every inner defence fails at once: the impl raises,
            # the wrapper's friendly jsonify raises with it, and the
            # registered 500 handler raises too. Before the shield,
            # the third failure propagated out of the app and the
            # server answered with its raw default page (proven in
            # the lab probe, 2026-12-11).
            m._start_trial_impl = _boom
            m.jsonify = _boom
            for k in list(spec.keys()):
                spec[k] = _boom
            resp = self.client.post('/start-trial', json={
                'email': 'fix2-shield@example.com', 'topic': 'Food'})
            body = resp.get_data(as_text=True)
            self.assertEqual(resp.status_code, 500)
            self.assertIn('server_error', body)
            self.assertNotIn(self._WERKZEUG_MARK, body)
        finally:
            m._start_trial_impl = orig_impl
            m.jsonify = orig_jsonify
            spec.clear()
            spec.update(orig_handlers)

    def test_3_failing_alert_cannot_replace_the_friendly_answer(self):
        m = self.app_module
        orig_alert = m._fire_monitoring_alert
        orig_fetch = m.fetch_one

        def _bad_alert(*a, **k):
            raise RuntimeError('alert channel down')

        def _bad_fetch(*a, **k):
            raise RuntimeError('bookkeeping broke mid-signup')

        try:
            m._fire_monitoring_alert = _bad_alert
            m.fetch_one = _bad_fetch
            resp = self.client.post('/start-trial', json={
                'email': 'fix2-alert@example.com', 'topic': 'Food'})
            body = resp.get_data(as_text=True)
            self.assertEqual(resp.status_code, 500)
            self.assertIn('server_error', body)
            self.assertNotIn(self._WERKZEUG_MARK, body)
        finally:
            m._fire_monitoring_alert = orig_alert
            m.fetch_one = orig_fetch

    def test_4_slow_send_still_answers_friendly(self):
        m = self.app_module
        orig_enqueue = m._enqueue_trial_activation

        def _slow_enqueue(payload):
            time.sleep(2)
            m._trial_activation_sent.add(
                (payload.get('email') or '').strip())

        try:
            m._enqueue_trial_activation = _slow_enqueue
            t0 = time.time()
            resp = self.client.post('/start-trial', json={
                'email': 'fix2-slow@example.com', 'topic': 'Food'})
            elapsed = time.time() - t0
            self.assertEqual(resp.status_code, 200,
                             resp.get_data(as_text=True))
            self.assertTrue(resp.get_json().get('ok'))
            self.assertLess(elapsed, 30)
        finally:
            m._enqueue_trial_activation = orig_enqueue
            m._trial_activation_sent.discard('fix2-slow@example.com')


if __name__ == '__main__':
    unittest.main()
