"""Receipt Window live source — GET /api/admin/stats/square (gate (e)).

Proves the deployed half of the Square Receipt Window
(RECEIPT-WINDOW-2026-12-08.md; TRIPLE-CHECK-2026-12-09 gate (e)): the
endpoint serves the watcher's tallies from the Square sync state —
per-member payment yes/no plus signup/payment status counts — under the
build's own admin auth, carrying name/email/country/plan/amount +
payment STATUS only (Square-Collects rule: no card data exists in this
system and none may appear in the payload).
"""
import importlib
import os
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

ADMIN = {'X-Admin-Key': 'ci-admin-key'}


class AdminStatsSquareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Env is process-global and db.py prefers SILVIUS_DB_PATH: save
        # every value we touch and restore them all in tearDownClass,
        # or later suites inherit this class's (deleted) temp DB.
        cls._saved_env = {k: os.environ.get(k) for k in
                          ('SILVIUS_DB_PATH', 'DB_PATH', 'ADMIN_API_KEY',
                           'SKIP_INIT_SEED')}
        cls.temp_dir = tempfile.TemporaryDirectory()
        db = os.path.join(cls.temp_dir.name, 'stats_square_test.db')
        os.environ['SILVIUS_DB_PATH'] = db
        os.environ['DB_PATH'] = db
        os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
        os.environ['SKIP_INIT_SEED'] = '1'
        import app as app_module
        cls.m = importlib.reload(app_module)
        cls.client = cls.m.app.test_client()

    @classmethod
    def tearDownClass(cls):
        for key, val in cls._saved_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        # Re-point the shared app module at a live DB before deleting
        # this class's temp dir (later suites import, not all reload).
        import app as app_module
        importlib.reload(app_module)
        cls.temp_dir.cleanup()

    def setUp(self):
        os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
        for table in ('subscribers', 'revenue_ledger'):
            try:
                self.m.execute_sql(f'DELETE FROM {table}', commit=True)
            except Exception:
                pass

    def _sub(self, email, plan='Standard', status='active',
             join_date='2026-12-08 10:00:00'):
        self.m.execute_sql(
            "INSERT INTO subscribers (email, plan, status, join_date) VALUES (?, ?, ?, ?)",
            (email, plan, status, join_date), commit=True)
        row = self.m.fetch_one("SELECT id FROM subscribers WHERE email = ?", (email,))
        return int(row['id'])

    def _ledger(self, sub_id, email, amount, status, source='square', tx='tx-1'):
        self.m.execute_sql(
            "INSERT INTO revenue_ledger (subscriber_id, customer_email, amount, status, transaction_id, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sub_id, email, amount, status, tx, source), commit=True)

    def test_01_auth_required(self):
        r = self.client.get('/api/admin/stats/square')
        self.assertEqual(r.status_code, 401)
        r = self.client.get('/api/admin/stats/square',
                            headers={'X-Admin-Key': 'wrong-key'})
        self.assertEqual(r.status_code, 401)

    def test_02_empty_book_zero_tallies_named_classes(self):
        r = self.client.get('/api/admin/stats/square', headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['source'], 'square_sync')
        self.assertEqual(body['members'], [])
        t = body['tallies']
        self.assertEqual(t['signups']['total'], 0)
        # Zero-count classes are named, never omitted (roll-up spec).
        self.assertEqual(t['payments']['processed'], 0)
        self.assertEqual(t['payments']['processing'], 0)
        self.assertEqual(t['payments']['failed'], 0)
        self.assertEqual(t['members_payment_yes'], 0)
        self.assertEqual(t['members_payment_no'], 0)

    def test_03_paid_member_yes_and_processed_tally(self):
        sid = self._sub('paid@example.com', plan='Standard')
        self._ledger(sid, 'paid@example.com', 9.99, 'paid', tx='sq-pay-1')
        r = self.client.get('/api/admin/stats/square', headers=ADMIN)
        body = r.get_json()
        t = body['tallies']
        self.assertEqual(t['signups']['total'], 1)
        self.assertEqual(t['signups']['by_plan'], {'Standard': 1})
        self.assertEqual(t['payments']['processed'], 1)
        self.assertEqual(t['payments']['amount_processed'], 9.99)
        self.assertEqual(t['members_payment_yes'], 1)
        m = body['members'][0]
        self.assertEqual(m['email'], 'paid@example.com')
        self.assertEqual(m['payment_yes_no'], 'yes')
        self.assertEqual(m['payment_status'], 'paid')
        self.assertEqual(m['amount_cents'], 999)
        self.assertEqual(m['plan'], 'Standard')

    def test_04_trial_and_failed_member_states(self):
        self._sub('trial@example.com', plan='trial', status='trial')
        sid = self._sub('failed@example.com', plan='Starter', status='past_due')
        self._ledger(sid, 'failed@example.com', 2.99, 'failed', tx='sq-pay-2')
        r = self.client.get('/api/admin/stats/square', headers=ADMIN)
        body = r.get_json()
        t = body['tallies']
        self.assertEqual(t['signups']['total'], 2)
        self.assertEqual(t['payments']['failed'], 1)
        self.assertEqual(t['payments']['processed'], 0)
        self.assertEqual(t['members_payment_yes'], 0)
        self.assertEqual(t['members_payment_no'], 2)
        by_email = {m['email']: m for m in body['members']}
        self.assertEqual(by_email['trial@example.com']['payment_yes_no'], 'no')
        self.assertEqual(by_email['trial@example.com']['payment_status'], 'none')
        self.assertEqual(by_email['failed@example.com']['payment_status'], 'failed')

    def test_05_non_square_ledger_rows_do_not_count(self):
        sid = self._sub('legacy@example.com')
        self._ledger(sid, 'legacy@example.com', 19.99, 'paid',
                     source='stripe', tx='st-pay-1')
        r = self.client.get('/api/admin/stats/square', headers=ADMIN)
        body = r.get_json()
        self.assertEqual(body['tallies']['payments']['processed'], 0)
        self.assertEqual(body['members'][0]['payment_yes_no'], 'no')

    def test_06_since_window_filters_members_and_payments(self):
        old = self._sub('old@example.com', join_date='2026-11-01 09:00:00')
        self._ledger(old, 'old@example.com', 9.99, 'paid', tx='sq-old')
        self._sub('new@example.com', join_date='2026-12-08 09:00:00')
        r = self.client.get('/api/admin/stats/square?since=2026-12-01',
                            headers=ADMIN)
        body = r.get_json()
        self.assertEqual(body['window']['since'], '2026-12-01')
        self.assertEqual([m['email'] for m in body['members']],
                         ['new@example.com'])
        r = self.client.get('/api/admin/stats/square?since=not-a-date',
                            headers=ADMIN)
        self.assertEqual(r.status_code, 400)

    def test_07_no_card_data_fields_anywhere(self):
        sid = self._sub('clean@example.com')
        self._ledger(sid, 'clean@example.com', 9.99, 'paid', tx='sq-pay-3')
        r = self.client.get('/api/admin/stats/square', headers=ADMIN)
        raw = r.get_data(as_text=True).lower()
        for banned in ('card_number', 'cardnumber', 'cvv', 'cvc',
                       'card_brand', 'fingerprint', 'exp_month'):
            self.assertNotIn(banned, raw)
        m = r.get_json()['members'][0]
        self.assertEqual(
            set(m.keys()),
            {'subscriber_id', 'name', 'email', 'country', 'language', 'plan',
             'signup_status', 'joined_at', 'payment_yes_no', 'payment_status',
             'amount', 'amount_cents', 'currency', 'last_payment_at',
             'square_customer_id', 'square_subscription_id', 'period_ends_at',
             'past_due_since', 'cancelled_at'})


if __name__ == '__main__':
    unittest.main()
