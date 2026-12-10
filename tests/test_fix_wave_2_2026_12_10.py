"""Fix Wave 2 (2026-12-10) — regression tests for James's
"fix all of this stuff" order over the day's four reports
(TIER-TRUTH F-1..F-4, LEAK-SWEEP L-1..L-15, MONEY-KEEPING-PLAN
MK-1/D-playbook, FIRE-DRILLS 3 build-seat fixes).

Isolation style, same as the wave-1 suite: env is set BEFORE the
app import; every test runs against this file's own temp book.
"""
import base64
import hashlib
import hmac
import json
import os
import sqlite3
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix='fixwave2-tests-')
_DB = os.path.join(_TMP, 'fixwave2.db')
os.environ['SILVIUS_DB_PATH'] = _DB
os.environ['DB_PATH'] = _DB
os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
os.environ['SKIP_INIT_SEED'] = '1'
_SIG_KEY = 'fixwave2-test-sig-key'
os.environ['SQUARE_WEBHOOK_SIG_KEY'] = _SIG_KEY

ADMIN = {'X-Admin-Key': 'ci-admin-key'}


def _square_post(client, payload):
    raw = json.dumps(payload).encode()
    url = 'http://localhost/webhook/square'
    sig = base64.b64encode(
        hmac.new(_SIG_KEY.encode(), url.encode() + raw,
                 hashlib.sha256).digest()).decode()
    return client.post('/webhook/square', data=raw, headers={
        'Content-Type': 'application/json',
        'x-square-hmacsha256-signature': sig})


def _payment_event(email, tx, amount_cents=999, status='COMPLETED'):
    payment = {'id': tx, 'status': status,
               'buyer_email_address': email}
    if amount_cents is not None:
        payment['amount_money'] = {'amount': amount_cents,
                                   'currency': 'USD'}
    return {'type': 'payment.updated', 'event_id': f'evt_{tx}',
            'data': {'object': {'payment': payment}}}


class Wave2AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.m = app_module
        cls.client = app_module.app.test_client()

    # ---------- F-1: promotion clears the trial expiry ----------
    def test_f1_promotion_clears_trial_and_beat_serves(self):
        m = self.m
        m.execute_sql(
            "INSERT INTO subscribers (email, plan, status,"
            " trial_expires_at, join_date) VALUES"
            " ('f1@example.com', 'trial', 'trial', '2020-01-01',"
            " datetime('now'))", commit=True)
        beat_sql = (
            "SELECT email FROM subscribers WHERE status NOT IN"
            " ('cancelled', 'unsubscribed')"
            " AND (trial_expires_at IS NULL"
            "      OR date(trial_expires_at) >= date('now'))"
            " AND email = 'f1@example.com'")
        self.assertEqual(m.fetch_one(beat_sql), None,
                         'expired trial must not be selected pre-pay')
        resp = _square_post(self.client,
                            _payment_event('f1@example.com', 'pay_f1'))
        self.assertEqual(resp.status_code, 200)
        sub = m.fetch_one(
            "SELECT plan, status, trial_expires_at FROM subscribers"
            " WHERE email = 'f1@example.com'")
        self.assertEqual(sub['plan'], 'Standard')
        self.assertEqual(sub['status'], 'active')
        self.assertIsNone(sub['trial_expires_at'])
        self.assertIsNotNone(m.fetch_one(beat_sql),
                             'promoted payer must be served after the'
                             ' old trial date')

    def test_f1_subscription_active_clears_trial(self):
        m = self.m
        m.execute_sql(
            "INSERT INTO subscribers (email, plan, status,"
            " trial_expires_at, join_date) VALUES"
            " ('f1b@example.com', 'trial', 'trial', '2020-06-01',"
            " datetime('now'))", commit=True)
        payload = {'type': 'subscription.created',
                   'event_id': 'evt_sub_f1b',
                   'data': {'object': {'subscription': {
                       'id': 'sub_f1b', 'customer_id': 'cust_f1b',
                       'status': 'ACTIVE',
                       'buyer_email_address': 'f1b@example.com'}}}}
        resp = _square_post(self.client, payload)
        self.assertEqual(resp.status_code, 200)
        sub = m.fetch_one(
            "SELECT status, trial_expires_at FROM subscribers"
            " WHERE email = 'f1b@example.com'")
        self.assertEqual(sub['status'], 'active')
        self.assertIsNone(sub['trial_expires_at'])

    # ---------- L-1: unlock-edition requires the signed token ----
    def test_l1_anonymous_and_enumeration_refused(self):
        c = self.client
        self.assertEqual(c.get('/api/unlock-edition').status_code, 401)
        self.assertEqual(
            c.get('/api/unlock-edition?article=1').status_code, 401)
        self.assertEqual(
            c.get('/api/unlock-edition?token=garbage').status_code, 401)

    def test_l1_valid_tokens_serve(self):
        m, c = self.m, self.client
        m.execute_sql(
            "INSERT INTO content_reservoir (niche_topic,"
            " finished_newsletter, is_used) VALUES ('General',"
            " '<p>Wave2 L1 body</p>', 0)", commit=True)
        row = m.fetch_one(
            "SELECT id FROM content_reservoir ORDER BY id DESC LIMIT 1")
        aid = row['id']
        drip = m._sign_token('l1@example.com', '0')
        self.assertEqual(
            c.get(f'/api/unlock-edition?token={drip}').status_code, 200)
        real = m._sign_token('l1@example.com', str(aid))
        self.assertEqual(
            c.get(f'/api/unlock-edition?token={real}').status_code, 200)
        # A token for a nonexistent article 404s even with a valid
        # ?article= pointing at a real one — the token, not the
        # parameter, is the entitlement.
        ghost = m._sign_token('l1@example.com', '99999999')
        self.assertEqual(
            c.get(f'/api/unlock-edition?token={ghost}&article={aid}')
            .status_code, 404)

    # ---------- L-4/L-5/L-6: the webhook books real money only ---
    def test_l4_order_events_never_book_or_promote(self):
        m = self.m
        payload = {'type': 'order.created', 'event_id': 'evt_ord1',
                   'data': {'object': {'order': {
                       'id': 'ord1',
                       'buyer_email_address': 'l4@example.com',
                       'total_money': {'amount': 1999,
                                       'currency': 'USD'}}}}}
        resp = _square_post(self.client, payload)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(m.fetch_one(
            "SELECT id FROM revenue_ledger WHERE"
            " customer_email = 'l4@example.com'"))
        self.assertIsNone(m.fetch_one(
            "SELECT id FROM subscribers WHERE"
            " email = 'l4@example.com'"))

    def test_l5_amountless_payment_never_promotes(self):
        m = self.m
        m.execute_sql(
            "INSERT INTO subscribers (email, plan, status, join_date)"
            " VALUES ('l5@example.com', 'trial', 'trial',"
            " datetime('now'))", commit=True)
        resp = _square_post(self.client, _payment_event(
            'l5@example.com', 'pay_l5', amount_cents=None))
        self.assertEqual(resp.status_code, 200)
        sub = m.fetch_one(
            "SELECT plan, status FROM subscribers"
            " WHERE email = 'l5@example.com'")
        self.assertEqual(sub['plan'], 'trial')
        self.assertEqual(sub['status'], 'trial')
        # And an unknown email with no amount creates NO stub.
        resp = _square_post(self.client, _payment_event(
            'l5ghost@example.com', 'pay_l5g', amount_cents=None))
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(m.fetch_one(
            "SELECT id FROM subscribers WHERE"
            " email = 'l5ghost@example.com'"))

    def test_l5_stub_created_at_the_tier_actually_paid(self):
        m = self.m
        resp = _square_post(self.client, _payment_event(
            'l5b@example.com', 'pay_l5b', amount_cents=299))
        self.assertEqual(resp.status_code, 200)
        sub = m.fetch_one(
            "SELECT plan, status FROM subscribers"
            " WHERE email = 'l5b@example.com'")
        self.assertEqual(sub['plan'], 'Starter')
        self.assertEqual(sub['status'], 'active')

    def test_l6_invoice_and_payment_events_book_once(self):
        m = self.m
        invoice_event = {
            'type': 'invoice.payment_made', 'event_id': 'evt_inv1',
            'data': {'object': {'invoice': {
                'id': 'inv1', 'subscription_id': 'sub_l6',
                'payments': [{'payment_id': 'pay_l6'}],
                'payment_requests': [{
                    'computed_amount_money': {'amount': 999,
                                              'currency': 'USD'}}],
                'buyer_email_address': 'l6@example.com'}}}}
        resp = _square_post(self.client, invoice_event)
        self.assertEqual(resp.status_code, 200)
        resp = _square_post(self.client,
                            _payment_event('l6@example.com', 'pay_l6'))
        self.assertEqual(resp.status_code, 200)
        rows = m.execute_sql(
            "SELECT COUNT(1) AS n FROM revenue_ledger"
            " WHERE transaction_id = 'pay_l6' AND status = 'paid'")
        n = rows[0]['n'] if isinstance(rows, list) and rows else None
        if n is None:
            row = m.fetch_one(
                "SELECT COUNT(1) AS n FROM revenue_ledger"
                " WHERE transaction_id = 'pay_l6' AND status = 'paid'")
            n = row['n']
        self.assertEqual(int(n), 1, 'one payment, one booking')

    def test_l6_amount_comes_from_the_payment_object(self):
        from blueprints.billing import _extract_amount
        payload = {'data': {'object': {
            'payment': {'id': 'p', 'status': 'COMPLETED',
                        'amount_money': {'amount': 999}},
            'order': {'line_items': [
                {'amount_money': {'amount': 55500}}]}}}}
        self.assertEqual(_extract_amount(payload), 9.99)

    # ---------- L-7b: partial refund never cancels ---------------
    def test_l7b_partial_refund_keeps_entitlement(self):
        m = self.m
        resp = _square_post(self.client, _payment_event(
            'l7@example.com', 'pay_l7', amount_cents=999))
        self.assertEqual(resp.status_code, 200)

        def refund_event(cents):
            return {'type': 'refund.updated', 'event_id': f'evt_r{cents}',
                    'data': {'object': {'refund': {
                        'id': f'ref{cents}', 'payment_id': 'pay_l7',
                        'status': 'COMPLETED',
                        'amount_money': {'amount': cents,
                                         'currency': 'USD'}}}}}
        resp = _square_post(self.client, refund_event(300))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json().get('routed'),
                         'refunded_partial')
        sub = m.fetch_one(
            "SELECT status FROM subscribers"
            " WHERE email = 'l7@example.com'")
        self.assertNotEqual(sub['status'], 'cancelled')
        resp = _square_post(self.client, refund_event(999))
        self.assertEqual(resp.get_json().get('routed'), 'refunded')
        sub = m.fetch_one(
            "SELECT status FROM subscribers"
            " WHERE email = 'l7@example.com'")
        self.assertEqual(sub['status'], 'cancelled')

    # ---------- L-2: public health is a bare ok ------------------
    def test_l2_health_surfaces_hide_internals(self):
        c = self.client
        body = c.get('/api/health').get_json()
        self.assertEqual(body, {'ok': True, 'status': 'online'})
        body = c.get('/api/health', headers=ADMIN).get_json()
        self.assertIn('telemetry', body)
        body = c.get('/api/system-status').get_json()
        self.assertNotIn('reservoir_total', body)
        body = c.get('/api/system-status', headers=ADMIN).get_json()
        self.assertIn('reservoir_total', body)
        body = c.get('/api/billing/health').get_json()
        self.assertEqual(body, {'ok': True})
        body = c.get('/api/billing/health', headers=ADMIN).get_json()
        self.assertIn('square', body)

    # ---------- L-14: terms, robots, sitemap, pricing ------------
    def test_l14_terms_carry_the_refund_policy(self):
        body = self.client.get('/terms').get_data(as_text=True)
        self.assertIn('Refund policy', body)
        # Contract updated 2026-12-10 (James's LRH ruling, 14:54
        # ET): the MK 7-day changed-mind assertion that stood here
        # is replaced by the LRH-form assertions in
        # LRHRefundConformanceTests below — a policy supersession,
        # not a weakened gate.
        self.assertIn('3 months', body)
        self.assertIn('#SIL-REF', body)
        self.assertIn('$2.99', body)
        self.assertIn('3 days', body)

    def test_l14_storefront_basics_exist(self):
        c = self.client
        self.assertEqual(c.get('/robots.txt').status_code, 200)
        sm = c.get('/sitemap.xml')
        self.assertEqual(sm.status_code, 200)
        self.assertIn('silvius.world/terms',
                      sm.get_data(as_text=True))
        self.assertEqual(c.get('/pricing').status_code, 302)

    def test_l14_faq_copy_is_true(self):
        import support_bot
        text = json.dumps(support_bot.SUPPORT_FAQS)
        self.assertNotIn('TESTER20', text)
        self.assertNotIn('sales.html', text)
        self.assertNotIn('silvius.world/vault', text)
        self.assertNotIn('14-day', text)
        self.assertNotIn('ADMIN_API_KEY', text)
        by_tag = {f['tag']: f['responses'][0]
                  for f in support_bot.SUPPORT_FAQS}
        self.assertIn('3 days', by_tag['trial_expired'])
        self.assertIn('$2.99', by_tag['trial_expired'])
        self.assertIn('$19.99', by_tag['trial_expired'])
        self.assertNotIn('24h', by_tag['unsubscribe'])
        self.assertNotIn('PAUSE', by_tag['unsubscribe'])

    def test_l14_static_pages_carry_no_dead_promises(self):
        for name in ('index.html', 'sales.html'):
            with open(os.path.join(REPO_ROOT, name)) as f:
                html = f.read()
            self.assertNotIn('TESTER20', html, name)
            self.assertNotIn('Real-time AI Alerts', html, name)
            self.assertNotIn('Real-time breaking alerts', html, name)
            self.assertNotIn('VIP Support', html, name)
            self.assertNotIn('VIP support channel', html, name)
            self.assertNotIn('6:30 AM', html, name)
        with open(os.path.join(REPO_ROOT, 'index.html')) as f:
            html = f.read()
        self.assertNotIn('Monthly (Starter-style)', html)
        self.assertIn('Weekly (Starter-style)', html)
        self.assertIn('preferred_delivery_time', html)
        self.assertIn('og:title', html)

    # ---------- L-11: the import endpoint ------------------------
    def test_l11_reservoir_import_endpoint(self):
        c = self.client
        payload = {'articles': [
            {'niche_topic': 'General',
             'finished_newsletter': '<p>seed one</p>'},
            {'niche_topic': 'General',
             'finished_newsletter': '<p>seed two</p>'}]}
        self.assertEqual(
            c.post('/api/admin/reservoir/import', json=payload)
            .status_code, 401)
        r = c.post('/api/admin/reservoir/import', json=payload,
                   headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()['inserted'], 2)
        r = c.post('/api/admin/reservoir/import', json=payload,
                   headers=ADMIN)
        self.assertEqual(r.get_json()['inserted'], 0)
        self.assertEqual(r.get_json()['skipped'], 2)

    # ---------- MK-1 + D-playbook endpoints ----------------------
    def test_mk_endpoints_behind_admin_key(self):
        c = self.client
        self.assertEqual(
            c.get('/api/admin/refunds/recognition').status_code, 401)
        r = c.get('/api/admin/refunds/recognition', headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        self.assertIn('held', r.get_json()['recognition'])
        self.assertEqual(
            c.get('/api/admin/refunds/evidence/f1@example.com')
            .status_code, 401)
        r = c.get('/api/admin/refunds/evidence/f1@example.com',
                  headers=ADMIN)
        self.assertEqual(r.status_code, 200)
        pack = r.get_json()['evidence']
        self.assertEqual(pack['subscriber']['email'], 'f1@example.com')
        self.assertIn('D-4', pack['playbook'])

    def test_mk_charge_opens_held_on_payment(self):
        m = self.m
        resp = _square_post(self.client, _payment_event(
            'mk@example.com', 'pay_mk', amount_cents=1999))
        self.assertEqual(resp.status_code, 200)
        row = m.fetch_one(
            "SELECT state, amount FROM charge_recognition"
            " WHERE transaction_id = 'pay_mk'")
        self.assertIsNotNone(row)
        self.assertEqual(row['state'], 'held')
        self.assertEqual(float(row['amount']), 19.99)

    # ---------- Drill fix: held_24h alert leg --------------------
    def test_drill_held_pending_rows_alert(self):
        m = self.m
        m.execute_sql(
            "INSERT INTO delivery_logs (email, subject, status,"
            " created_at) VALUES ('held@example.com', 's', 'pending',"
            " datetime('now', '-1 hour'))", commit=True)
        import monitoring
        snap = monitoring.run_health_snapshot()
        self.assertGreaterEqual(snap['delivery']['held_24h'], 1)
        ok, reason = monitoring.should_alert(snap)
        self.assertTrue(ok)
        self.assertIn('Held sends', reason)

    # ---------- L-12: failed trial send releases the claim -------
    def test_l12_failed_send_releases_claim(self):
        m = self.m
        m.execute_sql(
            "INSERT INTO content_reservoir (niche_topic,"
            " finished_newsletter, is_used) VALUES ('Wave2Topic',"
            " '<p>Wave2 L12 long-form briefing body for the claim"
            " release regression test.</p>', 0)", commit=True)
        row = m.fetch_one(
            "SELECT id FROM content_reservoir"
            " WHERE niche_topic = 'Wave2Topic'")
        aid = row['id']
        orig_seed = m.seed_reservoir_if_empty
        orig_send = m.delivery_agent_send
        m.seed_reservoir_if_empty = lambda topic: False
        try:
            m.delivery_agent_send = lambda *a, **k: False
            m._enqueue_trial_activation(
                {'email': 'l12@example.com', 'topic': 'Wave2Topic',
                 'plan': 'trial'})
            after = m.fetch_one(
                "SELECT is_used FROM content_reservoir WHERE id = ?",
                (aid,))
            self.assertEqual(int(after['is_used']), 0,
                             'failed send must release the claim')
            m.delivery_agent_send = lambda *a, **k: True
            m._enqueue_trial_activation(
                {'email': 'l12b@example.com', 'topic': 'Wave2Topic',
                 'plan': 'trial'})
            after = m.fetch_one(
                "SELECT is_used FROM content_reservoir WHERE id = ?",
                (aid,))
            self.assertEqual(int(after['is_used']), 1,
                             'proven send keeps the claim burned')
        finally:
            m.seed_reservoir_if_empty = orig_seed
            m.delivery_agent_send = orig_send


class Wave2UnitTests(unittest.TestCase):
    """Module-level tests on scratch books (no app import needed
    beyond what the modules pull themselves)."""

    def _scratch(self):
        path = os.path.join(_TMP, f"unit-{self._testMethodName}.db")
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        return conn

    # ---------- MK-1 recognition lifecycle -----------------------
    def test_mk_recognition_lifecycle(self):
        import money_recognition as mk
        conn = self._scratch()
        row = mk.record_charge(conn, 'tx1', 9.99,
                               email='u@example.com', subscriber_id=1)
        self.assertEqual(row['state'], 'held')
        self.assertTrue(row['window_close_at'] > row['charged_at'])
        # Idempotent: a re-delivered webhook never resets the window.
        row2 = mk.record_charge(conn, 'tx1', 9.99,
                                email='u@example.com', subscriber_id=1)
        self.assertEqual(row2['window_close_at'], row['window_close_at'])
        # Not graduated before the window closes / without proof.
        self.assertEqual(mk.refresh_graduation(conn), [])
        mk.mark_delivered_proven(conn, transaction_id='tx1')
        from datetime import datetime, timedelta
        future = datetime.now() + timedelta(days=mk.WINDOW_DAYS + 1)
        # Still inside the window at +1 day: no graduation.
        self.assertEqual(
            mk.refresh_graduation(conn, now=datetime.now()
                                  + timedelta(days=1)), [])
        self.assertEqual(mk.refresh_graduation(conn, now=future),
                         ['tx1'])
        self.assertEqual(mk.get_charge(conn, 'tx1')['state'],
                         'graduated')
        mk.record_charge(conn, 'tx2', 2.99, email='u@example.com')
        mk.set_state(conn, 'tx2', 'refunded')
        summary = mk.summary(conn)
        self.assertEqual(summary['graduated']['count'], 1)
        self.assertEqual(summary['refunded']['count'], 1)
        self.assertFalse(mk.set_state(conn, 'tx-unknown', 'refunded'))
        conn.close()

    # ---------- L-9 sunset stages --------------------------------
    def test_sunset_report_then_execute(self):
        import sunset
        import send_integrity
        conn = self._scratch()
        conn.execute(
            "CREATE TABLE subscribers (id INTEGER PRIMARY KEY,"
            " email TEXT, status TEXT, last_engaged TEXT,"
            " last_newsletter_sent_at TEXT)")
        send_integrity.ensure_schema(conn)
        conn.execute(
            "INSERT INTO subscribers (id, email, status, last_engaged,"
            " last_newsletter_sent_at) VALUES (1, 'old@example.com',"
            " 'active', datetime('now', '-100 days'),"
            " datetime('now', '-100 days'))")
        conn.execute(
            "INSERT INTO subscribers (id, email, status, last_engaged,"
            " last_newsletter_sent_at) VALUES (2, 'new@example.com',"
            " 'active', datetime('now'), datetime('now'))")
        conn.commit()
        res = sunset.run_sunset(conn)  # default: report-first
        self.assertEqual(len(res['candidates']), 1)
        self.assertEqual(res['transitions'], 0)
        row = conn.execute(
            "SELECT winback_sent_at FROM subscribers WHERE id = 1"
        ).fetchone()
        self.assertIsNone(row[0], 'report pass must change nothing')
        res = sunset.run_sunset(conn, execute=True)
        self.assertEqual(res['transitions'], 1)
        row = conn.execute(
            "SELECT winback_sent_at FROM subscribers WHERE id = 1"
        ).fetchone()
        self.assertIsNotNone(row[0])
        # Age the win-back past its window, still silent -> suppress.
        conn.execute(
            "UPDATE subscribers SET winback_sent_at ="
            " datetime('now', '-15 days') WHERE id = 1")
        conn.commit()
        res = sunset.run_sunset(conn, execute=True)
        self.assertEqual(len(res['due']), 1)
        status = conn.execute(
            "SELECT status FROM subscribers WHERE id = 1"
        ).fetchone()[0]
        self.assertEqual(status, 'suppressed')
        sup = conn.execute(
            "SELECT kind FROM suppressions"
            " WHERE email = 'old@example.com'").fetchone()
        self.assertEqual(sup[0], 'sunset')
        conn.close()

    # ---------- L-7a/L-7c refund queue ---------------------------
    def test_refund_effects_book_once(self):
        import refund_queue as rq
        conn = self._scratch()
        conn.execute(
            "CREATE TABLE revenue_ledger (id INTEGER PRIMARY KEY"
            " AUTOINCREMENT, subscriber_id INTEGER, customer_email"
            " TEXT, amount REAL, currency TEXT, status TEXT,"
            " transaction_id TEXT, source TEXT, created_at TEXT)")
        rq.ensure_tables(conn)
        item = {'subscriber_id': None, 'email': 'rq@example.com',
                'amount': 9.99, 'currency': 'USD',
                'transaction_id': 'pay_rq', 'ticket_id': None,
                'ref_no': '#SIL-REF-000001'}
        rq._record_refund_effects(conn, item, 'sq_ref_1',
                                  '2026-12-10T00:00:00Z')
        rq._record_refund_effects(conn, item, 'sq_ref_1',
                                  '2026-12-10T00:01:00Z')
        n = conn.execute(
            "SELECT COUNT(1) FROM revenue_ledger"
            " WHERE transaction_id = 'pay_rq'"
            " AND status = 'refunded'").fetchone()[0]
        self.assertEqual(n, 1, 'one refund, one ledger row')
        conn.close()

    def test_executing_sweep_recovers_stale_items(self):
        import refund_queue as rq
        conn = self._scratch()
        rq.ensure_tables(conn)
        conn.execute(
            "INSERT INTO refund_requests (ref_no, email, amount,"
            " status, executing_at, requested_at) VALUES"
            " ('#SIL-REF-000101', 'stale@example.com', 9.99,"
            " 'executing', datetime('now', '-2 hours'),"
            " datetime('now', '-3 hours'))")
        conn.execute(
            "INSERT INTO refund_requests (ref_no, email, amount,"
            " status, executing_at, requested_at) VALUES"
            " ('#SIL-REF-000102', 'fresh@example.com', 9.99,"
            " 'executing', datetime('now', '-1 minute'),"
            " datetime('now', '-2 minutes'))")
        conn.commit()
        swept = rq.sweep_stale_executing(conn)
        self.assertEqual(swept, 1)
        actionable = rq.list_actionable(conn)
        emails = [i['email'] for i in actionable]
        self.assertIn('stale@example.com', emails)
        self.assertNotIn('fresh@example.com', emails)
        status = conn.execute(
            "SELECT status FROM refund_requests"
            " WHERE email = 'fresh@example.com'").fetchone()[0]
        self.assertEqual(status, 'executing')
        conn.close()

    # ---------- Drill fix: simulation-dedupe parity --------------
    def test_sim_dedupe_parity(self):
        import asset_registry as ar
        conn = self._scratch()
        # Send keys are sha256 hex (the registry extracts them from
        # the activity detail with a 64-hex pattern).
        key = 'a' * 64
        other = 'b' * 64
        ar.record_delivery(conn, 'SLV-TEST-1',
                           subscriber='sim@example.com',
                           delivery_log_id=1, send_key=key)
        self.assertTrue(ar.already_recorded_for_send_key(
            conn, 'SLV-TEST-1', 'sim@example.com', key))
        self.assertFalse(ar.already_recorded_for_send_key(
            conn, 'SLV-TEST-1', 'sim@example.com', other))
        self.assertFalse(ar.already_recorded_for_send_key(
            conn, 'SLV-TEST-1', 'sim@example.com', None))
        conn.close()


class LRHRefundConformanceTests(unittest.TestCase):
    """James's LRH ruling (2026-12-10 14:54 ET): "The answer to
    this question is going to be what does LRH say to do."
    The LRH form (Refund Economics Dossier, Desk 2 — HCO PL
    23 Oct 1963 + HCO PL 1 Aug 1966): refund at once in full any
    refund demanded · no refund after 3 months from the end of the
    last service · refunds paid from the dedicated reserve · a
    refundee is closed to further service. These tests pin the
    public copy, the FAQ surfaces, the D-playbook default, and the
    queue's refundee-closed marking to that form, and pin the MK
    7-day changed-mind language OUT of public copy."""

    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.m = app_module
        cls.client = app_module.app.test_client()

    # ---------- public copy: /terms carries the LRH form --------
    def test_terms_carry_lrh_form(self):
        body = self.client.get('/terms').get_data(as_text=True)
        self.assertIn('in full, at once', body)
        self.assertIn('within 3 months of the end of your last'
                      ' service', body)
        self.assertIn('refund reserve', body)
        self.assertIn('closed to further service', body)
        # the always-refund classes ride inside "on demand"
        self.assertIn('duplicate charge', body)
        self.assertIn('unauthorized', body)
        # truthful elements kept
        self.assertIn('on the 1st of the month', body)
        self.assertIn('$2.99', body)
        self.assertIn('Cancelling stops the NEXT charge', body)

    def test_terms_carry_no_mk_7day_language(self):
        body = self.client.get('/terms').get_data(as_text=True)
        self.assertNotIn('Changed your mind', body)
        self.assertNotIn('changed-mind', body)
        self.assertNotIn('7 days', body)
        self.assertNotIn('substantially unconsumed', body)

    # ---------- FAQ surfaces: support_bot + knowledge base ------
    def test_faq_surfaces_carry_lrh_form(self):
        import support_bot
        by_tag = {f['tag']: f['responses'][0]
                  for f in support_bot.SUPPORT_FAQS}
        for tag in ('refund', 'payment_failed'):
            text = by_tag[tag]
            self.assertIn('3 months', text, tag)
            self.assertIn('closed to further service', text, tag)
            self.assertNotIn('7 days', text, tag)
            self.assertNotIn('changed-mind', text, tag)
            self.assertNotIn('substantially unconsumed', text, tag)
        self.assertIn('in full, at once', by_tag['refund'])
        with open(os.path.join(REPO_ROOT, 'support_knowledge.json')) \
                as f:
            kb = json.load(f)
        refund_entries = [e for e in kb['faqs']
                          if e.get('tag') == 'refund']
        self.assertTrue(refund_entries)
        kb_text = refund_entries[0]['responses'][0]
        self.assertIn('3 months', kb_text)
        self.assertIn('in full, at once', kb_text)
        self.assertIn('closed to further service', kb_text)
        whole = json.dumps(kb)
        self.assertNotIn('changed-mind', whole)
        self.assertNotIn('7 days of the charge', whole)

    # ---------- D-playbook default speaks the LRH form ----------
    def test_d1_default_is_lrh_form(self):
        import money_recognition as mr
        conn = sqlite3.connect(':memory:')
        pack = mr.evidence_pack(conn, 'nobody@example.com')
        d1 = pack['playbook']['D-1']
        self.assertIn('grant in full', d1)
        self.assertIn('3 months', d1)
        self.assertIn('closed to further', d1)
        self.assertNotIn('policy window', d1)
        self.assertIn('service_closure', pack)
        conn.close()

    # ---------- the queue marks the refundee closed -------------
    def test_execution_marks_refundee_closed_to_service(self):
        import customer_crm as crm
        import refund_queue as rq

        class _Rail:
            def refund(self, payment_id, amount_cents, currency,
                       idempotency_key, reason=None):
                return {'refund_id': 'sq-refund-lrh-1',
                        'status': 'COMPLETED'}

        conn = sqlite3.connect(':memory:')
        conn.execute(
            "CREATE TABLE subscribers (id INTEGER PRIMARY KEY"
            " AUTOINCREMENT, email TEXT UNIQUE, plan TEXT,"
            " status TEXT, join_date TEXT, square_customer_id TEXT)")
        conn.execute(
            "CREATE TABLE revenue_ledger (id INTEGER PRIMARY KEY"
            " AUTOINCREMENT, subscriber_id INTEGER,"
            " customer_email TEXT, amount REAL,"
            " currency TEXT DEFAULT 'USD', status TEXT,"
            " transaction_id TEXT, source TEXT, created_at TEXT)")
        conn.commit()
        cur = conn.execute(
            "INSERT INTO subscribers (email, plan, status,"
            " join_date) VALUES ('lrh@example.com', 'Standard',"
            " 'active', '2026-12-01T00:00:00Z')")
        sid = cur.lastrowid
        conn.commit()

        # before any refund: not closed
        self.assertFalse(
            rq.service_closure(conn, email='lrh@example.com')
            ['closed'])

        item = rq.enqueue_refund(
            conn, email='lrh@example.com', amount=9.99,
            reason='refund demanded', transaction_id='sq-pay-lrh',
            at='2026-12-10T19:00:00Z')
        batch = rq.approve_all(conn, approved_by='owner',
                               rail=_Rail(),
                               at='2026-12-10T19:01:00Z')
        self.assertEqual(batch['executed_count'], 1)
        done = rq.get_item(conn, item['id'])
        self.assertEqual(done['status'], 'executed')

        # the subscriber record is stamped closed, the flag reads
        # it back, and the timeline carries the event
        stamp = conn.execute(
            "SELECT closed_to_service_at FROM subscribers"
            " WHERE id = ?", (sid,)).fetchone()[0]
        self.assertIsNotNone(stamp)
        closure = rq.service_closure(conn, email='lrh@example.com')
        self.assertTrue(closure['closed'])
        self.assertEqual(closure['subscriber_id'], sid)
        hist = crm.customer_history(conn, sid)
        self.assertIn('closed_to_further_service',
                      [e['event_type'] for e in hist['events']])
        # the evidence pack surfaces the closure too
        import money_recognition as mr
        pack = mr.evidence_pack(conn, 'lrh@example.com')
        self.assertTrue(pack['service_closure'])
        conn.close()


if __name__ == '__main__':
    unittest.main()
