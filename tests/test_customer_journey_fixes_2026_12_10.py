"""
Customer-Journey Fix Wave (2026-12-10) — one test per finding from
the outside test James ordered (CUSTOMER-JOURNEY-TEST-2026-12-10.md):

 1. Every send carries a working one-click unsubscribe LINK in the
    body (+ List-Unsubscribe headers) — trial included.
 2. The unlock click opens the customer's OWN letter (the delivery
    record / his chosen topic), not the reservoir's first-unused.
 3. No unfilled placeholder / internal build marker reaches a
    customer surface — the send-path guard refuses; the engine no
    longer prints "{article_id}".
 4. The welcome subject says 3-Day, on every path that can carry it.
 5. The welcome IS the full letter (the teaser fallback is gone —
    day 0 delegates to the full activation send).
 6. A signup without the optional date fields succeeds — never a
    bare 500.
 7. The language entrance exists and routes: /es and /pt are doors,
    ?lang= is honoured, the signup stores the language.
 8. A signup whose welcome send fails answers an honest 503, never
    a silent ok.
 9. One sender identity: hello@silvius.world / "Silvius" defaults
    on every send path.
10. A restored book boots whole: boot convergence adds timezone
    (the audited union), and the admin scheduler-board answers 200.
"""
import importlib
import os
import sqlite3
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

# One shared scratch book for the whole module, fixed at import
# time (the house pattern, cf. test_fix_wave_2026_12_09): db.py
# freezes its DB_PATH at first import, so per-test temp dirs would
# strand later classes on a deleted file.
_TMP = tempfile.mkdtemp(prefix='cj-fixes-')
_DB = os.path.join(_TMP, 'cj.db')
os.environ['SILVIUS_DB_PATH'] = _DB
os.environ['DB_PATH'] = _DB
os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
os.environ['SKIP_INIT_SEED'] = '1'


class TestCustomerSurface(unittest.TestCase):
    """Pure-module rules: the guard, the scrub, the language map."""

    def test_guard_refuses_single_brace_placeholder(self):
        import customer_surface as cs
        self.assertIsNotNone(cs.guard_reason(
            'Hi', '<div>Volume {article_id}</div>'))

    def test_guard_refuses_double_brace_placeholder(self):
        import customer_surface as cs
        self.assertIsNotNone(cs.guard_reason(
            'Hi', '<p>{{ engine_version }}</p>'))

    def test_guard_refuses_internal_build_markers(self):
        import customer_surface as cs
        body = ('<footer>PHASE3.1.1_CONTROLLED_RETRY + '
                'INTERNAL_WORKER + HYDRAMETRIC</footer>')
        self.assertIsNotNone(cs.guard_reason('Hi', body))

    def test_guard_refuses_caller_supplied_marker(self):
        import customer_surface as cs
        self.assertIsNotNone(cs.guard_reason(
            'Hi', '<p>Engine: v11.0.6-XYZ</p>',
            extra_markers=('v11.0.6-XYZ',)))

    def test_guard_passes_clean_letter(self):
        import customer_surface as cs
        self.assertIsNone(cs.guard_reason(
            'Your 3-Day Silvius Trial (Food)',
            '<p>Real content, no placeholders.</p>'))

    def test_scrub_removes_placeholders_and_markers(self):
        import customer_surface as cs
        out = cs.scrub('<p>{article_id} INTERNAL_WORKER</p>')
        self.assertNotIn('{article_id}', out)
        self.assertNotIn('INTERNAL_WORKER', out)

    def test_unsubscribe_block_is_signed_and_idempotent(self):
        import customer_surface as cs
        html = '<html><body><p>Letter</p></body></html>'
        out = cs.inject_unsubscribe(html, 'a@b.co', 'secret-x')
        self.assertIn('/unsubscribe?token=', out)
        self.assertEqual(out, cs.inject_unsubscribe(
            out, 'a@b.co', 'secret-x'))

    def test_unsubscribe_copy_follows_language(self):
        import customer_surface as cs
        es = cs.unsubscribe_block('a@b.co', 's', language='es')
        self.assertIn('Cancelar la suscripción', es)

    def test_normalize_language_serves_only_stocked_languages(self):
        import customer_surface as cs
        self.assertEqual(cs.normalize_language('es'), 'es')
        self.assertEqual(cs.normalize_language('pt'), 'pt-BR')
        self.assertEqual(cs.normalize_language('pt-BR'), 'pt-BR')
        self.assertEqual(cs.normalize_language('fr'), 'en')
        self.assertEqual(cs.normalize_language(None), 'en')
        self.assertEqual(cs.normalize_language('EN'), 'en')


class TestClaimLanguage(unittest.TestCase):
    """reservoir_policy.claim_one honours the language cell."""

    def _fetch(self, rows):
        def fetch(sql, params):
            out = []
            for r in rows:
                if r.get('is_used'):
                    continue
                if 'COALESCE(language' in sql:
                    lang = params[1]
                    if (r.get('language') or 'en') != lang:
                        continue
                out.append(r)
            return out
        return fetch

    def _row(self, rid, lang, html):
        import datetime
        return {'id': rid, 'niche_topic': 'Food', 'language': lang,
                'finished_newsletter': html, 'is_used': 0,
                'raw_source_data': None,
                'created_at': datetime.datetime.now(
                    datetime.timezone.utc).isoformat()}

    def test_claim_prefers_matching_language(self):
        import reservoir_policy as rp
        rows = [self._row(1, 'en', '<p>EN</p>'),
                self._row(2, 'es', '<p>ES</p>')]
        got = rp.claim_one(self._fetch(rows), 'Food', language='es')
        self.assertIsNotNone(got)
        self.assertEqual(got['id'], 2)

    def test_claim_returns_none_when_language_cell_empty(self):
        import reservoir_policy as rp
        rows = [self._row(1, 'en', '<p>EN</p>')]
        self.assertIsNone(
            rp.claim_one(self._fetch(rows), 'Food', language='es'))


class TestDeliveryModule(unittest.TestCase):
    """delivery.py — the parallel send copy carries the same rules."""

    def setUp(self):
        os.environ.pop('RESEND_API_KEY', None)
        os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)
        from db import init_schema, execute_sql
        init_schema()
        try:
            execute_sql("DELETE FROM delivery_logs", commit=True)
        except Exception:
            pass

    def test_sender_defaults_are_the_house_identity(self):
        import inspect
        import delivery
        src = inspect.getsource(delivery.delivery_agent_send)
        self.assertIn("'hello@silvius.world'", src)
        self.assertNotIn('onboarding@resend.dev', src)
        self.assertNotIn('Silvius Empire', src)

    def test_send_carries_unsubscribe_link_and_headers(self):
        captured = {}

        class FakeEmails:
            def send(self, payload):
                captured.update(payload)
                return {'id': 'fake-1'}

        class FakeClient:
            emails = FakeEmails()

        from delivery import delivery_agent_send
        ok = delivery_agent_send(
            'reader@example.com', 'Your 3-Day Silvius Trial (Food)',
            '<html><body><p>A full letter.</p></body></html>',
            resend_client=FakeClient())
        self.assertTrue(ok)
        self.assertIn('/unsubscribe?token=', captured['html'])
        self.assertIn('/unsubscribe?token=',
                      captured['headers']['List-Unsubscribe'])
        self.assertEqual(captured['headers']['List-Unsubscribe-Post'],
                         'List-Unsubscribe=One-Click')

    def test_send_refused_when_body_carries_placeholder(self):
        from delivery import delivery_agent_send
        ok = delivery_agent_send(
            'reader@example.com', 'Subject',
            '<html><body><p>Issue {article_id}</p></body></html>')
        self.assertFalse(ok)
        from db import fetch_one
        row = fetch_one(
            "SELECT status FROM delivery_logs "
            "WHERE status = 'refused_content_guard' "
            "ORDER BY id DESC LIMIT 1")
        self.assertIsNotNone(row)


class _AppBase(unittest.TestCase):
    @classmethod
    def _boot_app(cls, db_path):
        os.environ['DB_PATH'] = db_path
        os.environ['SILVIUS_DB_PATH'] = db_path
        os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
        os.environ['SKIP_INIT_SEED'] = '1'
        import app as app_module
        cls.app_module = importlib.reload(app_module)
        cls.client = cls.app_module.app.test_client()

    def _seed_rights(self):
        """The deploy precondition (scripts/backfill_asset_registry.py
        seeds asset_rights from asset_rights_seed.json): without the
        rights record the asset gate refuses every photographed
        letter — correctly. Tests seed the record the same way."""
        import json
        m = self.app_module
        try:
            import asset_registry as _ar
            from db import get_connection as _gc
            _c = _gc()
            try:
                _ar.ensure_tables(_c)
            finally:
                _c.close()
        except Exception:
            pass
        seed_path = os.path.join(REPO_ROOT, 'asset_rights_seed.json')
        with open(seed_path, encoding='utf-8') as f:
            seed = json.load(f)
        for rec in seed.get('rights', []):
            try:
                m.execute_sql(
                    "INSERT OR IGNORE INTO asset_rights "
                    "(ref_key, kind, licence, basis, manifest_ref, "
                    "recorded_at) VALUES (?, ?, ?, ?, ?, "
                    "CURRENT_TIMESTAMP)",
                    (rec.get('ref_key'), rec.get('kind'),
                     rec.get('licence'), rec.get('basis'),
                     rec.get('manifest_ref')), commit=True)
            except Exception:
                pass

    def _seed_article(self, topic, marker, language=None):
        m = self.app_module
        if language is None:
            m.execute_sql(
                "INSERT INTO content_reservoir "
                "(niche_topic, finished_newsletter, is_used) "
                "VALUES (?, ?, 0)",
                (topic, f'<p>{marker}</p>'), commit=True)
        else:
            m.execute_sql(
                "INSERT INTO content_reservoir "
                "(niche_topic, finished_newsletter, is_used, language) "
                "VALUES (?, ?, 0, ?)",
                (topic, f'<p>{marker}</p>', language), commit=True)
        row = m.fetch_one(
            "SELECT id FROM content_reservoir ORDER BY id DESC LIMIT 1")
        return row['id']


class TestJourneyApp(_AppBase):
    @classmethod
    def setUpClass(cls):
        cls._boot_app(_DB)
        cls._seed_rights(cls)

    def setUp(self):
        m = self.app_module
        # A fresh book per test: the asset registry is book state
        # too — left uncleared, one test's registered letter trips
        # the likeness gate for the next test's (the gate working
        # as designed against a book that falsely remembers a
        # prior issue). asset_rights stays: it is the deploy
        # precondition, seeded once per class.
        for table in ('subscribers', 'content_reservoir',
                      'delivery_logs', 'asset_registry',
                      'asset_activity', 'asset_text_clusters',
                      'asset_counters'):
            try:
                m.execute_sql(f'DELETE FROM {table}', commit=True)
            except Exception:
                pass
        m._trial_activation_sent.clear()
        m._trial_activation_failed.clear()
        os.environ.pop('RESEND_API_KEY', None)

    # Finding 3 + 2: the engine prints the real issue number and the
    # customer's cadence — never the literal placeholder.
    def test_engine_prints_issue_number_and_cadence(self):
        m = self.app_module
        html = m.generate_premium_newsletter_1920s_v11_0_6(
            newsletter_sections=[{
                'title': 'Food', 'html': '<p>Body text here.</p>',
                'raw_text': 'Body text here.', 'image': '',
                'link': ''}],
            topic='Food', issue_number=42, cadence='Weekly')
        self.assertNotIn('{article_id}', html)
        self.assertNotIn('PHASE', html)
        self.assertIn('No. 42', html)
        self.assertIn('A Weekly Intelligence Briefing', html)
        self.assertIn('Silvius', html)

    def test_engine_without_number_prints_no_placeholder(self):
        m = self.app_module
        html = m.generate_premium_newsletter_1920s_v11_0_6(
            newsletter_sections=[{
                'title': 'Food', 'html': '<p>Body text here.</p>',
                'raw_text': 'Body text here.', 'image': '',
                'link': ''}],
            topic='Food')
        self.assertNotIn('{article_id}', html)
        self.assertNotIn('Volume I, No.', html)

    # Finding 4: the day-0 subject is one string on every path.
    # (celery is not installed in the lab venv, so the drip's half
    # of the parity is asserted on its source — the pre-check reads
    # the same _trial_subject_for the sender renders with.)
    def test_day_zero_subject_says_three_day_everywhere(self):
        celery_src = open(os.path.join(
            REPO_ROOT, 'celery_app.py'), encoding='utf-8').read()
        self.assertIn('Your 3-Day Silvius Trial ({t})', celery_src)
        self.assertIn(
            'Your 3-Day Silvius Trial ({topic.capitalize()})',
            celery_src)
        app_src = open(os.path.join(
            REPO_ROOT, 'app.py'), encoding='utf-8').read()
        self.assertIn(
            'f"Your 3-Day Silvius Trial ({tp.capitalize()})"', app_src)
        # No SUBJECT anywhere is built from a "1-Day" string (prose
        # quoting the old subject in fix comments is not a subject).
        import re
        for name in ('app.py', 'celery_app.py', 'scheduler.py',
                     'delivery.py'):
            src = open(os.path.join(
                REPO_ROOT, name), encoding='utf-8').read()
            self.assertIsNone(
                re.search(r"f['\"]Your 1-Day", src), name)
            self.assertIsNone(
                re.search(r"subject\s*=.*1-Day", src), name)

    # Finding 6: no optional date fields -> a successful signup.
    def test_signup_without_optional_date_fields_succeeds(self):
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        self._seed_article('Food', 'WELCOME-LETTER-BODY')
        resp = self.client.post('/start-trial', json={
            'email': 'plain@example.com', 'topic': 'Food'})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json().get('ok'))

    # Finding 7: the language is stored on the subscriber.
    # Fix 3A (2026-12-11) seed note: the Spanish article is banked
    # under its reservoir shelf name, 'Culinary Arts & Recipes'.
    # Banked under 'Food' it never reached this signup even before
    # Fix 3A — the at-signup seed purge deleted it and the 200
    # below was produced by serving the just-generated ENGLISH
    # piece to the Spanish customer, the exact serve Fix 3A gates.
    # The Finding-7 assertion (the stored language) is unchanged.
    def test_signup_stores_language(self):
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        self._seed_article('Culinary Arts & Recipes', 'CARTA-ES',
                           language='es')
        resp = self.client.post('/start-trial', json={
            'email': 'hola@example.com', 'topic': 'Food',
            'language': 'es'})
        self.assertEqual(resp.status_code, 200)
        row = self.app_module.fetch_one(
            "SELECT language, preferred_frequency FROM subscribers "
            "WHERE email = 'hola@example.com'")
        self.assertEqual(row['language'], 'es')

    # Finding 7: the doors exist and pre-select.
    def test_language_doors(self):
        resp = self.client.get('/es')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('window.__SLV_LANG="es"',
                      resp.get_data(as_text=True))
        resp = self.client.get('/pt')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('window.__SLV_LANG="pt-BR"',
                      resp.get_data(as_text=True))
        resp = self.client.get('/?lang=es')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('window.__SLV_LANG="es"',
                      resp.get_data(as_text=True))
        resp = self.client.get('/sales?lang=es')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('window.__SLV_LANG="es"',
                      resp.get_data(as_text=True))

    # Finding 8: a failed welcome send is an honest error, not ok.
    def test_signup_with_failed_welcome_send_is_honest_error(self):
        os.environ.pop('ALLOW_SIMULATE_DELIVERY', None)
        self._seed_article('Food', 'NEVER-SENT')
        resp = self.client.post('/start-trial', json={
            'email': 'plus+walk@example.com', 'topic': 'Food'})
        self.assertEqual(resp.status_code, 503)
        body = resp.get_json()
        self.assertEqual(body.get('error'), 'welcome_send_failed')
        self.assertIn('message', body)
        # The signup itself is kept — the failure is the send's.
        row = self.app_module.fetch_one(
            "SELECT email FROM subscribers "
            "WHERE email = 'plus+walk@example.com'")
        self.assertIsNotNone(row)

    # Finding 8, second leg: two DIFFERENT customers signing up
    # for the same topic must BOTH be served. Before the fix, the
    # pool hero was pool[0] for every new subscriber, so the
    # second letter scanned as the first's product at the likeness
    # gate (image exact match) and its send was refused.
    def test_two_same_topic_signups_both_served(self):
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        self._seed_article('Food', 'SHARED-TOPIC-STOCK')
        r1 = self.client.post('/start-trial', json={
            'email': 'first.same@example.com', 'topic': 'Food'})
        self.assertEqual(r1.status_code, 200, r1.get_data(as_text=True))
        r2 = self.client.post('/start-trial', json={
            'email': 'second.same@example.com', 'topic': 'Food'})
        self.assertEqual(r2.status_code, 200, r2.get_data(as_text=True))
        for em in ('first.same@example.com', 'second.same@example.com'):
            row = self.app_module.fetch_one(
                "SELECT status FROM delivery_logs "
                "WHERE target_email = ? AND status IN "
                "('sent', 'simulated') ORDER BY id DESC LIMIT 1",
                (em,))
            self.assertIsNotNone(row, em)

    def test_first_serve_hero_varies_by_recipient(self):
        import hero_rotation as hr
        from db import get_connection
        pool = [f'https://images.unsplash.com/photo-150000000000{i}-aaaa'
                for i in range(5)]
        conn = get_connection()
        try:
            picks = {hr.hero_for_subscriber(conn, pool,
                                            email=f'u{i}@example.com')
                     for i in range(6)}
        finally:
            conn.close()
        self.assertGreater(len(picks), 1)
        # Deterministic: the same recipient gets the same start.
        conn = get_connection()
        try:
            self.assertEqual(
                hr.hero_for_subscriber(conn, pool, email='u0@example.com'),
                hr.hero_for_subscriber(conn, pool, email='u0@example.com'))
        finally:
            conn.close()

    def test_first_serve_avoids_heroes_delivered_to_others(self):
        # The pair the likeness gate refuses: a first letter whose
        # hero already heads a letter DELIVERED to another customer.
        # The first serve must pick a different pool photograph.
        import hero_rotation as hr
        import asset_registry as ar
        from db import get_connection, execute_sql
        pool = [f'https://images.unsplash.com/photo-150000000000{i}-aaaa'
                for i in range(5)]
        conn = get_connection()
        try:
            ar.ensure_tables(conn)
            first_pick = hr.hero_for_subscriber(
                conn, pool, email='new@example.com')
            conn.execute(
                "INSERT INTO asset_registry (asset_id, kind, "
                "image_ref, status, created_at) VALUES "
                "('SLV-A-900001', 'issue', ?, 'issued', "
                "CURRENT_TIMESTAMP)", (first_pick,))
            conn.execute(
                "INSERT INTO asset_activity (asset_id, ts, actor, "
                "action, subscriber) VALUES ('SLV-A-900001', "
                "CURRENT_TIMESTAMP, 'asset-gate', 'delivered', "
                "'other@example.com')")
            conn.commit()
            second_pick = hr.hero_for_subscriber(
                conn, pool, email='new@example.com')
            self.assertNotEqual(second_pick, first_pick)
        finally:
            conn.close()
            try:
                execute_sql("DELETE FROM asset_registry WHERE "
                            "asset_id = 'SLV-A-900001'", commit=True)
                execute_sql("DELETE FROM asset_activity WHERE "
                            "asset_id = 'SLV-A-900001'", commit=True)
            except Exception:
                pass

    # Finding 2: a '0' token opens the letter the customer was sent
    # — identified by its issue number and topic, not the
    # reservoir's first-unused article (a different topic's letter).
    def test_unlock_zero_token_serves_the_delivered_letter(self):
        m = self.app_module
        food_id = self._seed_article('Food', 'THE-FOOD-LETTER')
        general_id = self._seed_article('General', 'THE-GENERAL-LETTER')
        m.execute_sql(
            "INSERT INTO subscribers (email, topic_preference, plan, "
            "status) VALUES ('foodie@example.com', 'Food', 'trial', "
            "'trial')", commit=True)
        m.execute_sql(
            "INSERT INTO delivery_logs (target_email, subject, "
            "status, article_id) VALUES ('foodie@example.com', "
            "'Your 3-Day Silvius Trial (Food)', 'sent', ?)",
            (food_id,), commit=True)
        token = m._sign_token('foodie@example.com', '0')
        resp = self.client.get(f'/api/unlock-edition?token={token}')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_data(as_text=True)
        self.assertIn(f'No. {food_id}', body)
        self.assertIn('>FOOD<', body)
        self.assertNotIn(f'No. {general_id}', body)
        self.assertNotIn('>GENERAL<', body)
        # Finding 1, portal half: the unlocked page offers the exit.
        self.assertIn('/unsubscribe?token=', body)


class TestRestoredBook(_AppBase):
    """Finding 10: a restored, schema-lagging book boots whole."""

    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(cls.temp_dir.name, 'restored.db')
        # The drill's restored-book shape: every column the board
        # selects EXCEPT timezone (the pre-fix convergence set).
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE subscribers ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT, "
            "plan TEXT, status TEXT, topic_preference TEXT, "
            "preferred_delivery_time TEXT, "
            "last_newsletter_sent_at TEXT, trial_expires_at TEXT, "
            "verified_at TEXT, join_date TEXT)")
        conn.execute(
            "INSERT INTO subscribers (email, plan, status, "
            "topic_preference) VALUES "
            "('restored@example.com', 'trial', 'trial', 'Food')")
        conn.commit()
        conn.close()
        cls._boot_app(db_path)

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def test_boot_convergence_adds_timezone(self):
        rows = self.app_module.execute_sql(
            "PRAGMA table_info(subscribers)") or []
        cols = {r['name'] for r in rows}
        self.assertIn('timezone', cols)
        self.assertIn('language', cols)
        self.assertIn('preferred_frequency', cols)

    def test_scheduler_board_answers_200_on_restored_book(self):
        resp = self.client.get(
            '/api/admin/scheduler-board',
            headers={'X-Admin-Key': 'ci-admin-key'})
        self.assertEqual(resp.status_code, 200)


if __name__ == '__main__':
    unittest.main()
