"""
Fix 3 (2026-12-11) — the letter in the customer's language + the
~30-second boundary escape. Evidence: CUSTOMER-JOURNEY-FIXES-2026-
12-10.md, "BUILD FIX 2 LIVE" addendum (ES re-walk 02:12–02:37 ET).

FIX 3A — the ES welcome SENT after Fix 2, but the letter was
ENGLISH: a "Food" signup claims a Food-topic row, the only Food
stock is ScoutAgent-generated at signup from English headlines,
and the seeded Spanish stock sits under the reservoir topic
"Culinary Arts & Recipes", never claimed. Two vocabularies for the
same shelves. The fix, in reservoir_policy (the shared claim):
 (1) claim_one reads the topic's whole shelf — door topic plus
     TOPIC_ALIASES shelf names (Food/Kitchen -> Culinary Arts &
     Recipes, Finance -> Market Intelligence, Productivity ->
     Founder Growth Playbooks) — merged newest-first.
 (2) The welcome serve (app._enqueue_trial_activation) is that
     claim and nothing else: the bare seed-row SELECT and the
     any-language fallback claim are gone, the at-signup generated
     piece is a candidate only for a customer of its own language,
     and no in-language claim for a non-English customer records
     the Finding-8 failure and sends NOTHING. The trial drip
     copies (app + celery) lost the same fallback.

FIX 3B — the Fix 2 shield verdict was PARTIAL: a signup whose
processing ran ~31–32s still answered the bare framework page.
Reproduced and measured in the lab (real HTTP against the booted
app, 2026-12-11): the app itself answers friendly at EVERY send
timing (2s -> 2.1s, 29s -> 29.0s, 31s -> 30.0s at wait expiry) —
the mechanism is TIME, not an exception. The route's answer
production was pre-wait work (unbounded; a blocked pre-wait step
added its full 20s on top of the wait in the probe) PLUS a fresh
30s wait anchored at wait-start, so a slow signup's friendly
answer was produced at/after the platform's ~30s request
boundary, and the page the customer received was the boundary
layer's own default — no in-app defence can fire on an answer the
app produced correctly but too late. The fix: ONE deadline
anchored at request receipt (_signup_answer_budget_seconds,
default 20s — a 10s margin under the boundary; healthy 11–13s
sends still resolve inside it), the Celery publish attempt
bounded to a 5s join, everything else (sentinel wait, in-flight
ok semantics, honest 503 on a recorded failure) unchanged.
"""
import importlib
import os
import sys
import tempfile
import time
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix='fix3-')
_DB = os.path.join(_TMP, 'fix3.db')

_HOUSE_IMG = 'static/hero/hero-culinary.webp'
_UNSP_RECORDED = ('https://images.unsplash.com/'
                  'photo-1451187580459-43490279c0fa'
                  '?auto=format&fit=crop&w=1200&q=80')
_UNSP_UNRECORDED = ('https://images.unsplash.com/'
                    'photo-1999999999999-abcdefabcdef'
                    '?auto=format&fit=crop&w=1200&q=80')
_WERKZEUG_MARK = 'The server encountered an internal error'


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
            f'{topic}, written for the Fix 3 acceptance suite, '
            f'with enough plain prose to stand as a letter body '
            f'on its own. {marker} closes the piece.</p>')
    app_module.execute_sql(
        "INSERT INTO content_reservoir "
        "(niche_topic, finished_newsletter, is_used, language, "
        "created_at) VALUES (?, ?, 0, ?, CURRENT_TIMESTAMP)",
        (topic, body, language), commit=True)
    row = app_module.fetch_one(
        "SELECT id FROM content_reservoir WHERE finished_newsletter = ?",
        (body,))
    return row['id']


class _Fix3Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app_module = _boot(_DB)
        cls.client = cls.app_module.app.test_client()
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

    def _sent(self, email):
        row = self.app_module.fetch_one(
            "SELECT status FROM delivery_logs "
            "WHERE target_email = ? AND status = 'simulated' "
            "ORDER BY id DESC LIMIT 1", (email,))
        return row is not None

    def _deliveries(self, email):
        row = self.app_module.fetch_one(
            "SELECT COUNT(*) AS n FROM delivery_logs "
            "WHERE target_email = ?", (email,))
        return row['n'] if row else 0

    def _is_used(self, rid):
        row = self.app_module.fetch_one(
            "SELECT is_used FROM content_reservoir WHERE id = ?",
            (rid,))
        return row['is_used'] if row else None

    def _subject(self, email):
        row = self.app_module.fetch_one(
            "SELECT subject FROM delivery_logs "
            "WHERE target_email = ? AND status = 'simulated' "
            "ORDER BY id DESC LIMIT 1", (email,))
        return row['subject'] if row else None


class TestLetterInCustomersLanguage(_Fix3Base):
    """Fix 3A acceptance."""

    def test_1_es_food_signup_gets_the_spanish_shelf_letter(self):
        es_id = _piece(self.app_module, 'Culinary Arts & Recipes',
                       'es', 'FIX3-ES-CULINARIA')
        en_id = _piece(self.app_module, 'Food', 'en',
                       'FIX3-EN-FOOD-DIRECT')
        resp = self._signup('fix3-es-food@example.com', 'Food', 'es')
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        self.assertTrue(resp.get_json().get('ok'))
        self.assertTrue(self._sent('fix3-es-food@example.com'))
        # The Spanish shelf piece was served; the English Food
        # piece was not touched.
        self.assertEqual(self._is_used(es_id), 1)
        self.assertEqual(self._is_used(en_id), 0)
        # The day-0 subject follows the day-0 rule (Finding 4's
        # uniform form) on the Spanish letter too.
        self.assertEqual(self._subject('fix3-es-food@example.com'),
                         'Your 3-Day Silvius Trial (Food)')

    def test_2_ptbr_food_signup_gets_the_portuguese_letter(self):
        pt_id = _piece(self.app_module, 'Culinary Arts & Recipes',
                       'pt-BR', 'FIX3-PT-CULINARIA')
        resp = self._signup('fix3-pt-food@example.com', 'Food', 'pt')
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        self.assertTrue(self._sent('fix3-pt-food@example.com'))
        self.assertEqual(self._is_used(pt_id), 1)

    def test_3_es_topic_with_no_spanish_stock_answers_honestly(self):
        # 'Tech' has no shelf alias and no stock in any language;
        # the only candidate the generation path offers is English.
        def _gen(topic):
            _piece(self.app_module, 'Tech', 'en',
                   'FIX3-EN-TECH-GENERATED')
            return True
        self.app_module.seed_reservoir_if_empty = _gen
        try:
            resp = self._signup('fix3-es-tech@example.com',
                                'Tech', 'es')
        finally:
            self.app_module.seed_reservoir_if_empty = (
                lambda topic: False)
        self.assertEqual(resp.status_code, 503,
                         resp.get_data(as_text=True))
        self.assertEqual(resp.get_json().get('error'),
                         'welcome_send_failed')
        # No letter of any language was sent to this customer:
        # zero delivery rows are addressed to him at all.
        self.assertFalse(self._sent('fix3-es-tech@example.com'))
        self.assertEqual(self._deliveries('fix3-es-tech@example.com'), 0)
        # The signup itself is kept — the failure is the stock's.
        row = self.app_module.fetch_one(
            "SELECT email FROM subscribers "
            "WHERE email = 'fix3-es-tech@example.com'")
        self.assertIsNotNone(row)

    def test_4_generated_piece_is_not_served_as_a_spanish_letter(self):
        # The at-signup generation path (ScoutAgent shape): seeding
        # succeeds and banks a fresh ENGLISH Food piece. The ES
        # signup must claim the banked Spanish shelf piece, and
        # the generated piece stays unused for an English customer.
        es_id = _piece(self.app_module, 'Culinary Arts & Recipes',
                       'es', 'FIX3-ES-BANKED')
        holder = {}

        def _gen(topic):
            holder['en_id'] = _piece(self.app_module, 'Food', 'en',
                                     'FIX3-EN-GENERATED-AT-SIGNUP')
            return True
        self.app_module.seed_reservoir_if_empty = _gen
        try:
            resp = self._signup('fix3-es-gen@example.com',
                                'Food', 'es')
        finally:
            self.app_module.seed_reservoir_if_empty = (
                lambda topic: False)
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        self.assertTrue(self._sent('fix3-es-gen@example.com'))
        self.assertEqual(self._is_used(es_id), 1)
        self.assertEqual(self._is_used(holder['en_id']), 0)

    def test_5_en_food_signup_unchanged(self):
        en_id = _piece(self.app_module, 'Culinary Arts & Recipes',
                       'en', 'FIX3-EN-SHELF')
        resp = self._signup('fix3-en-food@example.com', 'Food', 'en')
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        self.assertTrue(resp.get_json().get('ok'))
        self.assertTrue(self._sent('fix3-en-food@example.com'))
        self.assertEqual(self._is_used(en_id), 1)

    def test_6_rights_preference_holds_across_the_shelf(self):
        # Fix 2's preference, exercised through the alias: a newer
        # UNCOVERED Spanish shelf piece must not beat an older
        # COVERED one for a Food signup.
        covered_id = _piece(
            self.app_module, 'Culinary Arts & Recipes', 'es',
            'FIX3-ES-COVERED-OLDER', img_src=_UNSP_RECORDED)
        uncovered_id = _piece(
            self.app_module, 'Culinary Arts & Recipes', 'es',
            'FIX3-ES-UNCOVERED-NEWER', img_src=_UNSP_UNRECORDED)
        self.assertGreater(uncovered_id, covered_id)
        resp = self._signup('fix3-es-pref@example.com', 'Food', 'es')
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        self.assertTrue(self._sent('fix3-es-pref@example.com'))
        self.assertEqual(self._is_used(covered_id), 1)
        self.assertEqual(self._is_used(uncovered_id), 0)

    def test_7_claim_one_reads_the_shelf(self):
        import reservoir_policy as rp
        self.assertEqual(
            rp.topic_aliases('Food'),
            ['Food', 'Culinary Arts & Recipes'])
        self.assertEqual(
            rp.topic_aliases('Culinary Arts & Recipes'),
            ['Culinary Arts & Recipes'])
        self.assertEqual(rp.topic_aliases('Tech'), ['Tech'])

        rows = [
            {'id': 1, 'niche_topic': 'Food', 'language': 'es',
             'finished_newsletter': '<p>ES FOOD</p>', 'is_used': 0,
             'raw_source_data': None,
             'created_at': '2026-12-11T00:00:00+00:00'},
            {'id': 2, 'niche_topic': 'Culinary Arts & Recipes',
             'language': 'es',
             'finished_newsletter': '<p>ES SHELF</p>', 'is_used': 0,
             'raw_source_data': None,
             'created_at': '2026-12-11T00:00:00+00:00'},
        ]

        def fetch(sql, params):
            topic = params[0]
            lang = params[1] if 'COALESCE(language' in sql else None
            out = []
            for r in rows:
                if r['niche_topic'] != topic or r['is_used']:
                    continue
                if lang and (r['language'] or 'en') != lang:
                    continue
                out.append(r)
            return out
        got = rp.claim_one(fetch, 'Food', language='es')
        self.assertIsNotNone(got)
        self.assertEqual(got['id'], 2)


class TestSignupAnswerBoundary(_Fix3Base):
    """Fix 3B acceptance: with the answer budget set to 3s, sends
    completing at budget-eps / budget / budget+eps / well past all
    answer friendly, and the answer is PRODUCED inside the budget
    (plus slack) — never out at the old 30s."""

    BUDGET = '3'

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._orig_fallback = cls.app_module._send_trial_day_fallback
        # The route's background watcher would fire the real
        # fallback ~20s after a slow signup; neutralise it so a
        # late fire cannot leak into a later test's book.
        cls.app_module._send_trial_day_fallback = (
            lambda *a, **k: None)

    @classmethod
    def tearDownClass(cls):
        cls.app_module._send_trial_day_fallback = cls._orig_fallback
        super().tearDownClass()

    def setUp(self):
        os.environ['SIGNUP_ANSWER_BUDGET_SECONDS'] = self.BUDGET
        self._orig_enqueue = self.app_module._enqueue_trial_activation

    def tearDown(self):
        self.app_module._enqueue_trial_activation = self._orig_enqueue
        os.environ.pop('SIGNUP_ANSWER_BUDGET_SECONDS', None)

    def _fake_enqueue(self, delay, fail=False):
        m = self.app_module

        def _fake(payload):
            em = (payload.get('email') or '').strip()
            if em in m._trial_generation_in_progress:
                return
            m._trial_generation_in_progress.add(em)
            m._trial_activation_failed.discard(em)
            try:
                time.sleep(delay)
                if fail:
                    m._trial_activation_failed.add(em)
                else:
                    m._trial_activation_sent.add(em)
            finally:
                m._trial_generation_in_progress.discard(em)
        return _fake

    def _timed_signup(self, email, delay, fail=False):
        self.app_module._enqueue_trial_activation = (
            self._fake_enqueue(delay, fail=fail))
        t0 = time.time()
        resp = self.client.post('/start-trial', json={
            'email': email, 'topic': 'Food', 'language': 'en'})
        elapsed = time.time() - t0
        self.app_module._trial_activation_sent.discard(email)
        self.app_module._trial_activation_failed.discard(email)
        return resp, elapsed

    def _assert_friendly(self, resp, elapsed, ceiling=6.0):
        body = resp.get_data(as_text=True)
        self.assertNotIn(_WERKZEUG_MARK, body)
        self.assertLess(elapsed, ceiling,
                        f'answer produced at {elapsed:.1f}s — the '
                        f'boundary escape is still open')
        return body

    def test_1_send_just_inside_budget_answers_ok(self):
        resp, elapsed = self._timed_signup(
            'fix3-b-minus@example.com', 2.5)
        self._assert_friendly(resp, elapsed)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json().get('ok'))

    def test_2_send_at_budget_answers_friendly(self):
        resp, elapsed = self._timed_signup(
            'fix3-b-at@example.com', 3.0)
        self._assert_friendly(resp, elapsed)
        self.assertIn(resp.status_code, (200, 503))
        if resp.status_code == 200:
            self.assertTrue(resp.get_json().get('ok'))

    def test_3_send_just_past_budget_answers_inside_it(self):
        resp, elapsed = self._timed_signup(
            'fix3-b-plus@example.com', 3.5)
        body = self._assert_friendly(resp, elapsed)
        self.assertEqual(resp.status_code, 200, body)
        self.assertTrue(resp.get_json().get('ok'))

    def test_4_send_well_past_budget_answers_inside_it(self):
        resp, elapsed = self._timed_signup(
            'fix3-b-slow@example.com', 8.0)
        body = self._assert_friendly(resp, elapsed)
        self.assertEqual(resp.status_code, 200, body)
        self.assertTrue(resp.get_json().get('ok'))

    def test_5_failure_inside_budget_is_the_honest_503(self):
        resp, elapsed = self._timed_signup(
            'fix3-b-fail@example.com', 1.0, fail=True)
        body = self._assert_friendly(resp, elapsed)
        self.assertEqual(resp.status_code, 503, body)
        self.assertEqual(resp.get_json().get('error'),
                         'welcome_send_failed')

    def test_6_budget_helper_clamps(self):
        m = self.app_module
        os.environ.pop('SIGNUP_ANSWER_BUDGET_SECONDS', None)
        self.assertEqual(m._signup_answer_budget_seconds(), 20.0)
        os.environ['SIGNUP_ANSWER_BUDGET_SECONDS'] = '99'
        self.assertEqual(m._signup_answer_budget_seconds(), 20.0)
        os.environ['SIGNUP_ANSWER_BUDGET_SECONDS'] = 'junk'
        self.assertEqual(m._signup_answer_budget_seconds(), 20.0)
        os.environ['SIGNUP_ANSWER_BUDGET_SECONDS'] = '7.5'
        self.assertEqual(m._signup_answer_budget_seconds(), 7.5)


if __name__ == '__main__':
    unittest.main()
