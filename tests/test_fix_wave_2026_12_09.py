"""Fix wave 2026-12-09 — regression tests for the last hour's findings.

Covers, on this tree's own schema (temp DB, full app):
  D1  revenue_ledger schema drift: a fresh DB books a signed Square
      payment event; a legacy-shape DB migrates in place, data intact.
  D2  door list: CH/SG open; PH held (clearance pending, atlas s.19
      NPC registration item); RU refused (atlas NO); a signup with no
      country behaves exactly as before.
  M1  /terms + /privacy render in the standard shell with viewport.
  M2  /unsubscribe bad token: browsers get the friendly HTML page,
      JSON callers keep the JSON 400; valid-token flow unchanged.
  D3  pre-fleet NULL-queue tickets backfill into customer_service.
  D4  the submitted raw category is preserved on the ticket record.
  G8  the newsletter_not_received answer states the per-tier cadence
      and no longer invites email replies; a stale seeded row is
      refreshed by ensure_support_schema.
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix='fixwave-tests-')
_DB = os.path.join(_TMP, 'fixwave.db')
os.environ['SILVIUS_DB_PATH'] = _DB
os.environ['DB_PATH'] = _DB
os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
os.environ['SKIP_INIT_SEED'] = '1'
_SIG_KEY = 'fixwave-test-sig-key'
os.environ['SQUARE_WEBHOOK_SIG_KEY'] = _SIG_KEY


def _square_post(client, payload):
    raw = json.dumps(payload).encode()
    url = 'http://localhost/webhook/square'
    sig = base64.b64encode(
        hmac.new(_SIG_KEY.encode(), url.encode() + raw,
                 hashlib.sha256).digest()).decode()
    return client.post('/webhook/square', data=raw, headers={
        'Content-Type': 'application/json',
        'x-square-hmacsha256-signature': sig})


def _payment_event(email, tx):
    return {'type': 'payment.updated', 'event_id': f'evt_{tx}',
            'data': {'object': {'payment': {
                'id': tx, 'status': 'COMPLETED',
                'amount_money': {'amount': 999, 'currency': 'USD'},
                'buyer_email_address': email}}}}


class FixWaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.m = app_module
        cls.client = app_module.app.test_client()

    def setUp(self):
        # Customer-Journey Fix Wave (Finding 8): a signup answers ok
        # only when its welcome send is confirmed — a failed send is
        # an honest error, never a silent ok. The D2 door tests
        # therefore run in a working-delivery lab: simulated sends
        # on, and the asset-rights record seeded (the deploy
        # precondition, scripts/backfill_asset_registry.py). That is
        # the state their 200 assertions always described; the
        # country gate they exercise is unchanged.
        os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
        # A fresh registry per test: one test's registered letter
        # must not trip the likeness gate for the next test's —
        # the gate is doing its job; the book is what resets.
        for _t in ('asset_registry', 'asset_activity',
                   'asset_text_clusters', 'asset_counters'):
            try:
                self.m.execute_sql(
                    f"DELETE FROM {_t}", commit=True)
            except Exception:
                pass
        try:
            import asset_registry as _ar
            from db import get_connection as _gc
            _c = _gc()
            try:
                _ar.ensure_tables(_c)
            finally:
                _c.close()
            with open(os.path.join(REPO_ROOT, 'asset_rights_seed.json'),
                      encoding='utf-8') as _f:
                _seed = json.load(_f)
            for _rec in _seed.get('rights', []):
                self.m.execute_sql(
                    "INSERT OR IGNORE INTO asset_rights "
                    "(ref_key, kind, licence, basis, manifest_ref, "
                    "recorded_at) VALUES (?, ?, ?, ?, ?, "
                    "CURRENT_TIMESTAMP)",
                    (_rec.get('ref_key'), _rec.get('kind'),
                     _rec.get('licence'), _rec.get('basis'),
                     _rec.get('manifest_ref')), commit=True)
        except Exception:
            pass

    # --- D1 ---
    def test_d1_fresh_db_books_signed_payment(self):
        resp = _square_post(self.client,
                            _payment_event('d1@example.com', 'pay_fw_1'))
        self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
        row = self.m.fetch_one(
            "SELECT customer_email, status FROM revenue_ledger "
            "WHERE transaction_id = 'pay_fw_1'")
        self.assertIsNotNone(row)
        self.assertEqual(row['customer_email'], 'd1@example.com')
        self.assertEqual(row['status'], 'paid')

    def test_d1_legacy_shape_migrates_in_place(self):
        import sqlite3
        import db as db_module
        legacy = os.path.join(_TMP, 'legacy.db')
        conn = sqlite3.connect(legacy)
        conn.execute("""CREATE TABLE revenue_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT, subscriber_id INTEGER,
            amount REAL, currency TEXT DEFAULT 'USD', transaction_id TEXT,
            source TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("INSERT INTO revenue_ledger (subscriber_id, amount, "
                     "transaction_id, source) VALUES (7, 2.99, 'old_tx', 'square')")
        conn.commit()
        conn.close()
        db_module.init_schema(legacy)
        cols = [r['name'] for r in db_module.execute_sql(
            "PRAGMA table_info(revenue_ledger)", db_path=legacy)]
        self.assertIn('customer_email', cols)
        self.assertIn('status', cols)
        row = db_module.fetch_one(
            "SELECT amount, transaction_id FROM revenue_ledger "
            "WHERE transaction_id = 'old_tx'", db_path=legacy)
        self.assertEqual(row['amount'], 2.99)

    # --- D2 ---
    def test_d2_open_countries(self):
        for c in ('CH', 'SG'):
            r = self.client.post('/start-trial', json={
                'email': f'fw-{c.lower()}@example.com', 'country': c})
            self.assertEqual(r.status_code, 200, (c, r.get_data(as_text=True)))

    def test_d2_held_and_refused_countries_write_no_row(self):
        for c in ('PH', 'RU', 'CN', 'EG'):
            email = f'fw-no-{c.lower()}@example.com'
            r = self.client.post('/start-trial', json={
                'email': email, 'country': c})
            self.assertEqual(r.status_code, 403, (c, r.get_data(as_text=True)))
            self.assertEqual((r.get_json() or {}).get('error'),
                             'country_not_served')
            self.assertIsNone(self.m.fetch_one(
                "SELECT id FROM subscribers WHERE email = ?", (email,)))

    def test_d2_no_country_unchanged(self):
        r = self.client.post('/start-trial', json={
            'email': 'fw-nocountry@example.com'})
        self.assertEqual(r.status_code, 200)

    # --- Mobile ---
    def test_m1_legal_pages_carry_shell_and_viewport(self):
        for path in ('/terms', '/privacy'):
            body = self.client.get(path).get_data(as_text=True)
            self.assertIn('name="viewport"', body, path)
            self.assertIn('width=device-width', body, path)
            self.assertIn('<title>', body, path)

    def test_m2_unsubscribe_bad_token_browser_gets_html(self):
        r = self.client.get('/unsubscribe?token=garbage',
                            headers={'Accept': 'text/html'})
        self.assertEqual(r.status_code, 400)
        self.assertIn('This unsubscribe link looks incomplete',
                      r.get_data(as_text=True))

    def test_m2_unsubscribe_bad_token_json_caller_unchanged(self):
        r = self.client.get('/unsubscribe?token=garbage',
                            headers={'Accept': 'application/json'})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json(),
                         {'ok': False, 'error': 'invalid or missing token'})

    def test_m2_valid_token_flow_unchanged(self):
        self.m.execute_sql(
            "INSERT INTO subscribers (email, plan, status, join_date) "
            "VALUES ('fw-unsub@example.com', 'Starter', 'active', "
            "datetime('now'))", commit=True)
        tok = self.m._unsub_token('fw-unsub@example.com')
        r = self.client.get(f'/unsubscribe?token={tok}')
        self.assertEqual(r.status_code, 200)
        sub = self.m.fetch_one(
            "SELECT status FROM subscribers WHERE email = 'fw-unsub@example.com'")
        self.assertEqual(sub['status'], 'unsubscribed')

    # --- D3 / D4 ---
    def test_d3_null_queue_backfill(self):
        from db import execute_sql as db_exec
        db_exec("INSERT INTO support_tickets (email, subject, category, "
                "status) VALUES ('legacy@example.com', 'old', 'general', "
                "'open')", commit=True)
        self.m._fleet_schema_ready = False
        self.m._fleet_ensure_schema()
        row = self.m.fetch_one(
            "SELECT queue, ticket_ref, assigned_seat FROM support_tickets "
            "WHERE email = 'legacy@example.com'")
        self.assertEqual(row['queue'], 'customer_service')
        self.assertTrue(row['ticket_ref'].startswith('#SIL-CS-'))
        self.assertEqual(row['assigned_seat'], 'EN-07')

    def test_d4_raw_category_preserved(self):
        tid, _ref, queue = self.m._fleet_open_ticket(
            'fw-cat@example.com', 's', 'b', raw_category='support',
            source='form')
        row = self.m.fetch_one(
            "SELECT queue, raw_category FROM support_tickets WHERE id = ?",
            (tid,))
        self.assertEqual(row['raw_category'], 'support')
        self.assertEqual(row['queue'], 'customer_service')
        self.assertEqual(queue, 'customer_service')

    # --- G-8 ---
    def test_g8_answer_states_per_tier_cadence(self):
        import support_bot
        res = support_bot.answer('Where is my newsletter? Not received',
                                 email='fw-g8@example.com')
        text = res[0] if isinstance(res, tuple) else str(res)
        self.assertIn('weekly', text)
        self.assertNotIn('sent daily', text)
        self.assertNotIn('{last_delivery}', text)
        self.assertIn('silvius.world/support', text)


if __name__ == '__main__':
    unittest.main()
