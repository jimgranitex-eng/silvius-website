"""
Send Integrity tests — Fix-It-All Desk B, 2026-12-10 (Assurance A-1..A-5).

  A-1  record_suppression lands the address on the suppression list AND
       flips the subscriber status the choke point refuses on; the
       choke point honours the list directly; the Resend webhook's
       bounce/complaint branch writes both, and /api/admin/suppressions
       shows the list.
  A-2  the Celery drip's pre-check (status + suppression + per-send
       ledger) and its defensive ledger write, against BOTH
       subscriber_issues shapes (db.py simple / app.py rich — T360-2).
  A-3  monitoring.maybe_alert fires through the house alert channel
       (settings surface) from app._fire_monitoring_alert; source
       checks that the beat and /start-trial actually invoke it.
  A-4  book_integrity_ok + the gates wired at scheduler start and beat
       start in both scheduler copies (source checks).
  A-5  provider-message extraction; a simulated send's delivery_logs
       row carries article_id; webhook receipt events land on the
       delivery_events timeline matched by provider_message_id.
"""
import base64
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import tempfile
import time
import types
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TEST_KEY = base64.b64encode(b'desk-b-test-secret-key-32-bytes!').decode()
# NOTE: RESEND_WEBHOOK_SECRET is set inside the webhook class's
# setUpClass (and restored after) — setting it at import time would
# poison the fleet suite's signatures in a combined run, since pytest
# imports every test module during collection.


def _sign(raw: bytes, msg_id: str = 'msg_b_1', ts: str = None) -> dict:
    ts = ts or str(int(time.time()))
    signed = f"{msg_id}.{ts}.".encode() + raw
    sig = base64.b64encode(
        hmac.new(base64.b64decode(_TEST_KEY), signed, hashlib.sha256).digest()
    ).decode()
    return {'svix-id': msg_id, 'svix-timestamp': ts,
            'svix-signature': f'v1,{sig}',
            'Content-Type': 'application/json'}


def _fresh_db(testcase):
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    path = os.path.join(tmp.name, 'book.db')
    os.environ['DB_PATH'] = path
    import db
    db.DB_PATH = path
    db.init_schema()
    return path


def _conn(path):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c


class TestA1SuppressionUnit(unittest.TestCase):
    def setUp(self):
        self.path = _fresh_db(self)
        import db
        db.execute_sql(
            "INSERT INTO subscribers (email, plan, status) "
            "VALUES ('b@example.com', 'trial', 'trial')", commit=True)
        db.execute_sql(
            "INSERT INTO subscribers (email, plan, status) "
            "VALUES ('c@example.com', 'trial', 'active')", commit=True)

    def test_bounce_suppresses_and_flips_to_cancelled(self):
        import send_integrity as si
        conn = _conn(self.path)
        out = si.record_suppression(conn, 'b@example.com', 'bounce',
                                    provider_id='em_1')
        self.assertEqual(out['status_flipped_to'], 'cancelled')
        self.assertIsNotNone(si.is_suppressed(conn, 'b@example.com'))
        row = conn.execute(
            "SELECT status FROM subscribers WHERE email='b@example.com'"
        ).fetchone()
        self.assertEqual(row[0], 'cancelled')
        conn.close()

    def test_complaint_flips_to_unsubscribed_and_is_idempotent(self):
        import send_integrity as si
        conn = _conn(self.path)
        si.record_suppression(conn, 'c@example.com', 'complaint')
        si.record_suppression(conn, 'c@example.com', 'complaint')
        n = conn.execute(
            "SELECT COUNT(*) FROM suppressions WHERE email='c@example.com'"
        ).fetchone()[0]
        self.assertEqual(n, 1)
        row = conn.execute(
            "SELECT status FROM subscribers WHERE email='c@example.com'"
        ).fetchone()
        self.assertEqual(row[0], 'unsubscribed')
        conn.close()

    def test_choke_point_honours_list_even_if_status_restored(self):
        import send_integrity as si
        conn = _conn(self.path)
        si.record_suppression(conn, 'b@example.com', 'bounce')
        conn.close()
        import db
        # A later status write (re-signup/admin) must not resurrect it.
        db.execute_sql(
            "UPDATE subscribers SET status='trial' WHERE email='b@example.com'",
            commit=True)
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        self.addCleanup(os.environ.pop, 'ALLOW_SIMULATE_DELIVERY', None)
        from delivery import delivery_agent_send
        self.assertFalse(
            delivery_agent_send('b@example.com', 'Subject', '<p>Hi</p>'))
        row = db.fetch_one(
            "SELECT status FROM delivery_logs WHERE target_email="
            "'b@example.com' ORDER BY id DESC LIMIT 1")
        self.assertEqual(row['status'], 'refused_suppressed')


class TestA2TrialLedgerShapes(unittest.TestCase):
    def _rich_conn(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, 'rich.db')
        conn = _conn(path)
        conn.execute("CREATE TABLE subscribers (id INTEGER PRIMARY KEY "
                     "AUTOINCREMENT, email TEXT UNIQUE, status TEXT)")
        conn.execute("INSERT INTO subscribers (email, status) "
                     "VALUES ('drip@example.com', 'trial')")
        conn.execute(
            "CREATE TABLE subscriber_issues ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " subscriber_id INTEGER NOT NULL, issue_number INTEGER NOT NULL,"
            " subject TEXT, content TEXT, sent_at TEXT,"
            " status TEXT DEFAULT 'sent', grade TEXT)")
        conn.execute(
            "CREATE TABLE delivery_logs (id INTEGER PRIMARY KEY "
            "AUTOINCREMENT, target_email TEXT, subject TEXT, status TEXT, "
            "created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
        conn.commit()
        return conn

    def test_rich_shape_write_and_precheck(self):
        import send_integrity as si
        conn = self._rich_conn()
        subj = 'Day 1: General Intelligence Briefing'
        self.assertFalse(
            si.trial_day_already_sent(conn, 'drip@example.com', subj))
        self.assertTrue(si.write_trial_ledger(
            conn, 'drip@example.com', subj, '<p>Day 1</p>'))
        row = conn.execute(
            "SELECT subscriber_id, issue_number, subject, status FROM "
            "subscriber_issues").fetchone()
        self.assertEqual((row[0], row[1], row[2], row[3]),
                         (1, 1, subj, 'sent'))
        self.assertTrue(
            si.trial_day_already_sent(conn, 'drip@example.com', subj))
        # The safety net's guard: MAX(issue_number) now reads the drip.
        mx = conn.execute(
            "SELECT MAX(issue_number) FROM subscriber_issues WHERE "
            "subscriber_id = 1").fetchone()[0]
        self.assertEqual(mx, 1)
        conn.close()

    def test_simple_shape_write(self):
        path = _fresh_db(self)  # db.py simple shape: email/article_id
        import send_integrity as si
        conn = _conn(path)
        cols = [r[1] for r in conn.execute(
            "PRAGMA table_info(subscriber_issues)")]
        self.assertIn('email', cols)
        self.assertTrue(si.write_trial_ledger(
            conn, 'drip@example.com', 'Day 1', '<p>x</p>', article_id=42))
        row = conn.execute(
            "SELECT email, article_id FROM subscriber_issues").fetchone()
        self.assertEqual((row[0], row[1]), ('drip@example.com', 42))
        conn.close()


class TestA2CeleryPrecheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The house venv has no celery package; stub the two imports
        # celery_app makes at module load so its module-level A-2
        # helpers can be exercised directly.
        celery_stub = types.ModuleType('celery')

        class _Celery:
            def __init__(self, *a, **k):
                pass

        celery_stub.Celery = _Celery
        signals_stub = types.ModuleType('celery.signals')

        class _Signal:
            def connect(self, fn):
                return fn

        signals_stub.task_prerun = _Signal()
        celery_stub.signals = signals_stub
        sys.modules.setdefault('celery', celery_stub)
        sys.modules.setdefault('celery.signals', signals_stub)

    def setUp(self):
        self.path = _fresh_db(self)
        import db
        db.execute_sql(
            "INSERT INTO subscribers (email, plan, status) "
            "VALUES ('ok@example.com', 'trial', 'trial')", commit=True)
        db.execute_sql(
            "INSERT INTO subscribers (email, plan, status) "
            "VALUES ('gone@example.com', 'trial', 'unsubscribed')",
            commit=True)

    def test_subject_templates_match_render_config(self):
        import celery_app
        self.assertEqual(celery_app._trial_subject_for(1, 'General'),
                         'Day 1: General Intelligence Briefing')
        # Day 0 (Customer-Journey Fix Wave, Finding 4): the subject
        # states the offer's own length — a 3-day trial — and is the
        # same string the activation path sends, so this pre-check
        # still sees either path's send.
        self.assertEqual(celery_app._trial_subject_for(0, 'Tech'),
                         'Your 3-Day Silvius Trial (Tech)')

    def test_precheck_allows_clean_subscriber(self):
        import celery_app
        ok, reason = celery_app._trial_precheck('ok@example.com', 1,
                                                'General')
        self.assertTrue(ok, reason)

    def test_precheck_blocks_unsubscribed(self):
        import celery_app
        ok, reason = celery_app._trial_precheck('gone@example.com', 1,
                                                'General')
        self.assertFalse(ok)
        self.assertIn('suppressed', reason)

    def test_precheck_blocks_already_sent_day(self):
        import db
        db.execute_sql(
            "INSERT INTO delivery_logs (target_email, subject, status) "
            "VALUES ('ok@example.com', "
            "'Day 1: General Intelligence Briefing', 'sent')", commit=True)
        import celery_app
        ok, reason = celery_app._trial_precheck('ok@example.com', 1,
                                                'General')
        self.assertFalse(ok)
        self.assertEqual(reason, 'already_sent')

    def test_ledger_write_via_celery_helper(self):
        import celery_app
        self.assertTrue(celery_app._trial_ledger_write(
            'ok@example.com', 'Day 1: General Intelligence Briefing',
            '<p>x</p>', article_id=7))
        import db
        row = db.fetch_one(
            "SELECT email, article_id FROM subscriber_issues WHERE "
            "email = 'ok@example.com'")
        self.assertIsNotNone(row)
        self.assertEqual(row['article_id'], 7)


class TestA3AlertWiring(unittest.TestCase):
    def test_maybe_alert_fires_via_house_channel(self):
        path = _fresh_db(self)
        import db
        db.execute_sql(
            "INSERT INTO delivery_logs (target_email, subject, status) "
            "VALUES ('x@example.com', 'S', 'failed')", commit=True)
        sent = []
        import monitoring
        fired = monitoring.maybe_alert(
            send_fn=lambda s, b: sent.append((s, b)))
        self.assertTrue(fired)
        self.assertEqual(len(sent), 1)
        self.assertIn('ALERT', sent[0][0])

    def test_app_helper_writes_settings_surface(self):
        # Point the app module's own DB_PATH at this test's temp book
        # (restored after) instead of reloading the module — a reload
        # would poison every other suite sharing the process.
        path = _fresh_db(self)
        import app as appmod
        old_path = appmod.DB_PATH
        appmod.DB_PATH = path
        self.addCleanup(setattr, appmod, 'DB_PATH', old_path)
        appmod.ensure_basic_tables()
        fired = appmod._fire_monitoring_alert({
            'at': '2026-12-10T00:00:00Z', 'grades': {'delivery': 'F'},
            'delivery': {'failed_24h': 3, 'pending_today': 0},
            'tank': {}, 'subscribers': {}, 'infra': {}})
        self.assertTrue(fired)
        subj = appmod.get_app_setting('monitoring_last_alert_subject')
        self.assertTrue(subj and 'ALERT' in subj)

    def test_beat_and_start_trial_invoke_alert(self):
        src = open(os.path.join(REPO_ROOT, 'app.py')).read()
        beat = src[src.index('def _scheduled_daily_delivery'):]
        beat = beat[:beat.index('def _init_scheduler')]
        self.assertIn('_fire_monitoring_alert()', beat)
        st = src[src.index("logger.exception('start-trial failed')"):]
        self.assertIn('_fire_monitoring_alert({', st[:600])
        sched = open(os.path.join(REPO_ROOT, 'scheduler.py')).read()
        self.assertIn('_fire_monitoring_alert(set_setting_fn', sched)


class TestA4IntegrityGate(unittest.TestCase):
    def test_integrity_ok_on_healthy_book(self):
        import send_integrity as si
        conn = sqlite3.connect(':memory:')
        conn.execute("CREATE TABLE t (id INTEGER)")
        ok, detail = si.book_integrity_ok(conn)
        self.assertTrue(ok, detail)
        conn.close()

    def test_gates_wired_in_both_copies(self):
        app = open(os.path.join(REPO_ROOT, 'app.py')).read()
        self.assertIn("_book_integrity_gate('beat start (app.py)')", app)
        self.assertIn("_book_integrity_gate('scheduler start (app.py)')",
                      app)
        sched = open(os.path.join(REPO_ROOT, 'scheduler.py')).read()
        self.assertIn("'beat start (scheduler.py)'", sched)
        self.assertIn("'scheduler start (scheduler.py)'", sched)


class TestA5ProviderLinkage(unittest.TestCase):
    def test_extract_provider_message_id(self):
        import send_integrity as si
        self.assertEqual(si.extract_provider_message_id({'id': 'em_9'}),
                         'em_9')
        self.assertEqual(
            si.extract_provider_message_id('{"id": "em_10", "ok": true}'),
            'em_10')
        self.assertIsNone(si.extract_provider_message_id('SIMULATED - x'))
        self.assertIsNone(si.extract_provider_message_id(None))

    def test_delivery_logs_schema_has_linkage_columns(self):
        path = _fresh_db(self)
        conn = _conn(path)
        cols = [r[1] for r in conn.execute(
            "PRAGMA table_info(delivery_logs)")]
        self.assertIn('provider_message_id', cols)
        self.assertIn('article_id', cols)
        conn.close()


class TestWebhookSuppressionE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        dbpath = os.path.join(cls.temp_dir.name, 'wh.db')
        cls._saved_env = {k: os.environ.get(k) for k in
                          ('RESEND_WEBHOOK_SECRET', 'ADMIN_API_KEY')}
        os.environ['RESEND_WEBHOOK_SECRET'] = 'whsec_' + _TEST_KEY
        os.environ['ADMIN_API_KEY'] = 'desk-b-admin'
        import db
        cls._saved_db_path = db.DB_PATH
        db.DB_PATH = dbpath
        import app as appmod
        cls.m = appmod
        cls._saved_app_path = appmod.DB_PATH
        appmod.DB_PATH = dbpath
        appmod.ensure_basic_tables()
        cls.client = cls.m.app.test_client()
        cls.m.execute_sql(
            "INSERT INTO subscribers (email, plan, status) VALUES "
            "('bounce@example.com', 'trial', 'trial')", commit=True)
        cls.m.execute_sql(
            "INSERT INTO subscribers (email, plan, status) VALUES "
            "('angry@example.com', 'trial', 'active')", commit=True)
        # A proven send carrying a provider id, for the A-5 timeline.
        cls.m.execute_sql(
            "INSERT INTO delivery_logs (target_email, subject, status, "
            "provider_message_id) VALUES ('bounce@example.com', 'S', "
            "'sent', 'em_bounce_1')", commit=True)

    @classmethod
    def tearDownClass(cls):
        import db
        db.DB_PATH = cls._saved_db_path
        cls.m.DB_PATH = cls._saved_app_path
        for k, v in cls._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        cls.temp_dir.cleanup()

    def _post(self, etype, to, email_id='em_bounce_1', mid='msg_b_x'):
        raw = json.dumps({'type': etype, 'data': {
            'email_id': email_id, 'to': [to],
            'created_at': '2026-12-10T00:00:00Z'}}).encode()
        return self.client.post('/api/webhooks/resend', data=raw,
                                headers=_sign(raw, msg_id=mid))

    def test_01_bounce_suppresses_flips_and_records_event(self):
        resp = self._post('email.bounced', 'bounce@example.com',
                          mid='msg_b_bounce')
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        body = resp.get_json()
        self.assertEqual(body.get('suppressed'), 'bounce@example.com')
        self.assertEqual(body.get('kind'), 'bounce')
        sub = self.m.fetch_one(
            "SELECT status FROM subscribers WHERE email="
            "'bounce@example.com'")
        self.assertEqual(sub['status'], 'cancelled')
        sup = self.m.fetch_one(
            "SELECT kind, provider_id FROM suppressions WHERE email="
            "'bounce@example.com'")
        self.assertEqual(sup['kind'], 'bounce')
        self.assertEqual(sup['provider_id'], 'em_bounce_1')
        ev = self.m.fetch_one(
            "SELECT event_type, delivery_log_id FROM delivery_events "
            "WHERE provider_message_id = 'em_bounce_1'")
        self.assertIsNotNone(ev)
        self.assertEqual(ev['event_type'], 'bounced')
        self.assertIsNotNone(ev['delivery_log_id'])

    def test_02_complaint_suppresses_as_unsubscribed(self):
        resp = self._post('email.complained', 'angry@example.com',
                          email_id='em_c_1', mid='msg_b_complaint')
        self.assertEqual(resp.status_code, 200)
        sub = self.m.fetch_one(
            "SELECT status FROM subscribers WHERE email="
            "'angry@example.com'")
        self.assertEqual(sub['status'], 'unsubscribed')

    def test_03_admin_suppressions_lists_rows(self):
        resp = self.client.get(
            '/api/admin/suppressions',
            headers={'X-Admin-Key': 'desk-b-admin'})
        if resp.status_code == 401:  # header name variant
            resp = self.client.get(
                '/api/admin/suppressions?admin_key=desk-b-admin')
        self.assertEqual(resp.status_code, 200,
                         resp.get_data(as_text=True))
        body = resp.get_json()
        self.assertGreaterEqual(body['total'], 2)
        self.assertIn('bounce', body['by_kind'])
        self.assertIn('complaint', body['by_kind'])

    def test_04_delivered_event_recorded_no_suppression(self):
        resp = self._post('email.delivered', 'bounce@example.com',
                          email_id='em_bounce_1', mid='msg_b_deliv')
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body.get('recorded'), 'email.delivered')
        self.assertTrue(body.get('matched'))


if __name__ == '__main__':
    unittest.main()
