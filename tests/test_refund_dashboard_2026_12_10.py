"""Owner's Refund Queue + Approve-All (James's rulings
2026-12-07 17:03 ET · 2026-12-10 01:56 ET).

The law: refunds come to James; no AI executes one. At scale he
clicks APPROVE ALL once on a house dashboard — never one-by-one,
never inside Square. This suite covers the lab build
(refund_queue.py + blueprints/refunds.py) with the Square rail
MOCKED throughout — no test ever touches the real rail:

  RF1  intake lands a prepared refund as 'pending', numbered from
       the fleet REF series, stamped with the customer's SLV-C
       number, on their retention timeline; re-intake of the same
       ticket does not duplicate.
  RF2  intake from a fleet ticket carries the ticket's own
       #SIL-REF-#### number — one item, one number.
  RF3  the notifier digest: count / total / oldest + the one-line
       shape the consolidated reports carry.
  RF4  the owner's strike: a pending item can be removed (and is
       then invisible to approve-all); an executed item cannot.
  RF5  approve-all with a mock rail: the batch approval record is
       written (who/when/what it covered); successes execute and
       write the ledger fact, mark the cycle 'refunded', land on
       the timeline, and close the linked ticket; one failure
       mid-batch stays listed as 'failed' with its error and does
       not block the rest.
  RF6  idempotency: re-clicking approve-all never re-refunds an
       executed item (rail call count frozen); the failed item is
       retried under the new click and succeeds.
  RF7  the guardrail: executing an unapproved item is refused
       (pending state, and approved-state with no real batch record
       behind it). With the execution flag off, approve-all records
       the approval and parks the batch INERT — no rail is touched.
  RF8  db.py canonical schema carries both refund tables.
  RF9  blueprint end-to-end: the dashboard demands the key, the
       page renders the list + APPROVE ALL, intake/remove/
       approve-all work through the API (inert by default).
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
import refund_queue as rq


class MockRail:
    """Stands in for Square. Records every call; fails on demand."""

    def __init__(self, fail_payment_ids=()):
        self.calls = []
        self.fail_payment_ids = set(fail_payment_ids)

    def refund(self, payment_id, amount_cents, currency,
               idempotency_key, reason=None):
        self.calls.append({'payment_id': payment_id,
                           'amount_cents': amount_cents,
                           'currency': currency,
                           'idempotency_key': idempotency_key,
                           'reason': reason})
        if payment_id in self.fail_payment_ids:
            raise RuntimeError('Square declined: card issuer refused')
        return {'refund_id': f'sq-refund-{len(self.calls)}',
                'status': 'COMPLETED'}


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
    # Production shape: canonical support tables + the fleet's
    # additive columns (app.py _fleet_ensure_schema).
    conn.execute(
        "CREATE TABLE support_tickets (id INTEGER PRIMARY KEY"
        " AUTOINCREMENT, email TEXT, subject TEXT, category TEXT,"
        " priority TEXT DEFAULT 'normal', status TEXT DEFAULT 'open',"
        " escalated INTEGER DEFAULT 0, escalate_reason TEXT,"
        " assigned_to TEXT DEFAULT 'bot', queue TEXT, ticket_ref TEXT,"
        " language TEXT, source TEXT, escalation TEXT,"
        " assigned_seat TEXT, raw_category TEXT,"
        " created_at TEXT DEFAULT CURRENT_TIMESTAMP, resolved_at TEXT)")
    conn.execute(
        "CREATE TABLE support_messages (id INTEGER PRIMARY KEY"
        " AUTOINCREMENT, ticket_id INTEGER, role TEXT, content TEXT,"
        " via TEXT DEFAULT 'bot',"
        " created_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    conn.commit()
    return conn


def _add_sub(conn, email):
    cur = conn.execute(
        "INSERT INTO subscribers (email, plan, status, join_date)"
        " VALUES (?, 'Standard', 'active', '2026-12-01T00:00:00Z')",
        (email,))
    conn.commit()
    return cur.lastrowid


class RefundQueueModuleTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop('REFUND_EXECUTION_ENABLED', None)
        self.conn = _bare_db()

    def tearDown(self):
        self.conn.close()

    def test_rf1_intake_pending_numbered_on_timeline(self):
        sid = _add_sub(self.conn, 'ada@example.com')
        item = rq.enqueue_refund(
            self.conn, email='ada@example.com', amount=9.99,
            reason='charged twice', ticket_ref='#SIL-REF-0007',
            transaction_id='sq-pay-1', at='2026-12-10T05:00:00Z')
        self.assertEqual(item['status'], 'pending')
        self.assertEqual(item['ref_no'], '#SIL-REF-0001')
        self.assertEqual(item['customer_no'], 'SLV-C-000001')
        self.assertEqual(item['subscriber_id'], sid)
        hist = crm.customer_history(self.conn, sid)
        self.assertIn('refund_requested',
                      [e['event_type'] for e in hist['events']])
        # re-intake under the same ref returns the same item
        again = rq.enqueue_refund(
            self.conn, email='ada@example.com', amount=9.99,
            ref_no=item['ref_no'])
        self.assertEqual(again['id'], item['id'])
        self.assertEqual(len(rq.list_all(self.conn)), 1)
        with self.assertRaises(ValueError):
            rq.enqueue_refund(self.conn, email='a@b.c', amount=0)

    def test_rf2_intake_from_ticket_carries_its_ref_number(self):
        _add_sub(self.conn, 'grace@example.com')
        cur = self.conn.execute(
            "INSERT INTO support_tickets (email, subject, category,"
            " queue, ticket_ref, escalation) VALUES"
            " ('grace@example.com', 'refund please', 'billing',"
            " 'billing', '#SIL-REF-0042', 'refund')")
        self.conn.commit()
        item = rq.enqueue_from_ticket(
            self.conn, cur.lastrowid, amount=19.99,
            transaction_id='sq-pay-9')
        self.assertEqual(item['ref_no'], '#SIL-REF-0042')
        self.assertEqual(item['ticket_ref'], '#SIL-REF-0042')
        self.assertEqual(item['customer_no'], 'SLV-C-000001')
        # the ticket door is idempotent too
        again = rq.enqueue_from_ticket(
            self.conn, cur.lastrowid, amount=19.99,
            transaction_id='sq-pay-9')
        self.assertEqual(again['id'], item['id'])
        self.assertEqual(len(rq.list_all(self.conn)), 1)

    def test_rf3_digest_shape_and_line(self):
        rq.enqueue_refund(self.conn, email='a@x.com', amount=10.0,
                          at='2026-12-10T00:00:00Z')
        rq.enqueue_refund(self.conn, email='b@x.com', amount=2.50,
                          at='2026-12-10T02:00:00Z')
        d = rq.digest(self.conn, at='2026-12-10T05:30:00Z')
        self.assertEqual(d['count'], 2)
        self.assertEqual(d['total'], 12.50)
        self.assertEqual(d['oldest_age_hours'], 5.5)
        self.assertEqual(
            d['line'], '2 refunds waiting, $12.50 total, oldest 5.5h')
        self.assertEqual(rq.digest(_bare_db())['line'],
                         '0 refunds waiting')

    def test_rf4_owner_strike(self):
        item = rq.enqueue_refund(self.conn, email='a@x.com', amount=5.0)
        struck = rq.remove_item(self.conn, item['id'],
                                removed_by='owner')
        self.assertEqual(struck['status'], 'removed')
        self.assertEqual(rq.digest(self.conn)['count'], 0)
        batch = rq.approve_all(self.conn, approved_by='owner',
                               rail=MockRail())
        self.assertEqual(batch['item_count'], 0)
        with self.assertRaises(ValueError):
            rq.remove_item(self.conn, item['id'])

    def _seed_two(self):
        sid = _add_sub(self.conn, 'ada@example.com')
        crm.assign_customer_no(self.conn, sid)
        cycle = crm.open_cycle(self.conn, sid,
                               start_at='2026-12-01T00:00:00Z')
        self.conn.execute(
            "INSERT INTO revenue_ledger (subscriber_id, customer_email,"
            " amount, status, transaction_id, source, cycle_no)"
            " VALUES (?, 'ada@example.com', 9.99, 'paid', 'sq-pay-1',"
            " 'square', ?)", (sid, cycle['cycle_no']))
        cur = self.conn.execute(
            "INSERT INTO support_tickets (email, subject, category,"
            " queue, ticket_ref, escalation) VALUES"
            " ('ada@example.com', 'refund please', 'billing',"
            " 'billing', '#SIL-REF-0001', 'refund')")
        # the fleet drew that number from the series — the counter
        # stands at 1, as it does in production
        rq.ensure_tables(self.conn)
        self.conn.execute(
            "INSERT OR REPLACE INTO support_ticket_counters"
            " (queue, last_seq) VALUES ('REF', 1)")
        self.conn.commit()
        ticket_id = cur.lastrowid
        good = rq.enqueue_from_ticket(
            self.conn, ticket_id, amount=9.99,
            transaction_id='sq-pay-1', at='2026-12-10T05:00:00Z')
        bad = rq.enqueue_refund(
            self.conn, email='bob@example.com', amount=19.99,
            reason='never arrived', transaction_id='sq-pay-bad',
            at='2026-12-10T05:05:00Z')
        return sid, cycle, ticket_id, good, bad

    def test_rf5_approve_all_executes_batch_failure_isolated(self):
        sid, cycle, ticket_id, good, bad = self._seed_two()
        rail = MockRail(fail_payment_ids={'sq-pay-bad'})
        batch = rq.approve_all(self.conn, approved_by='owner',
                               rail=rail, at='2026-12-10T06:00:00Z')
        # the approval record: who / when / what it covered
        self.assertEqual(batch['batch_no'], 'SLV-RFB-0001')
        self.assertEqual(batch['approved_by'], 'owner')
        self.assertEqual(batch['item_count'], 2)
        self.assertEqual(batch['total_amount'], 29.98)
        self.assertEqual(batch['execution_mode'], 'live')
        self.assertEqual(batch['executed_count'], 1)
        self.assertEqual(batch['failed_count'], 1)
        self.assertEqual(len(rail.calls), 2)
        self.assertEqual(rail.calls[0]['idempotency_key'], 'SIL-REF-0001')
        self.assertEqual(rail.calls[0]['amount_cents'], 999)

        done = rq.get_item(self.conn, good['id'])
        self.assertEqual(done['status'], 'executed')
        self.assertTrue(done['square_refund_id'])
        # ledger fact written
        row = self.conn.execute(
            "SELECT amount, status, source FROM revenue_ledger WHERE"
            " status = 'refunded'").fetchone()
        self.assertEqual(row, (9.99, 'refunded', 'owner-refund-queue'))
        # the cycle it touched is marked
        cyc = self.conn.execute(
            "SELECT status FROM customer_cycles WHERE subscriber_id = ?",
            (sid,)).fetchone()
        self.assertEqual(cyc[0], 'refunded')
        # timeline carries the fact
        hist = crm.customer_history(self.conn, sid)
        self.assertIn('refund_executed',
                      [e['event_type'] for e in hist['events']])
        # the linked ticket closed with the outcome
        tkt = self.conn.execute(
            "SELECT status, resolved_at FROM support_tickets WHERE"
            " id = ?", (ticket_id,)).fetchone()
        self.assertEqual(tkt[0], 'resolved')
        self.assertIsNotNone(tkt[1])
        msg = self.conn.execute(
            "SELECT content FROM support_messages WHERE ticket_id = ?"
            " AND role = 'system'", (ticket_id,)).fetchone()
        self.assertIn('SIL-REF-0001', msg[0])
        # the failure stayed listed, with its error, for the next round
        failed = rq.get_item(self.conn, bad['id'])
        self.assertEqual(failed['status'], 'failed')
        self.assertIn('declined', failed['error'])
        self.assertEqual(rq.digest(self.conn)['count'], 1)
        # an executed item can never be struck after the fact
        with self.assertRaises(ValueError):
            rq.remove_item(self.conn, good['id'])

    def test_rf6_reclick_never_double_refunds(self):
        _sid, _cyc, _tid, good, bad = self._seed_two()
        rail = MockRail(fail_payment_ids={'sq-pay-bad'})
        rq.approve_all(self.conn, approved_by='owner', rail=rail)
        self.assertEqual(len(rail.calls), 2)
        rail.fail_payment_ids.clear()
        batch2 = rq.approve_all(self.conn, approved_by='owner',
                                rail=rail)
        # only the failed item was retried; the executed one was not
        # picked up again — the rail saw exactly one more call
        self.assertEqual(batch2['item_count'], 1)
        self.assertEqual(len(rail.calls), 3)
        self.assertEqual(rail.calls[-1]['payment_id'], 'sq-pay-bad')
        self.assertEqual(rq.get_item(self.conn, bad['id'])['status'],
                         'executed')
        self.assertEqual(rq.digest(self.conn)['count'], 0)
        # a third click on an empty queue executes nothing
        batch3 = rq.approve_all(self.conn, approved_by='owner',
                                rail=rail)
        self.assertEqual(batch3['item_count'], 0)
        self.assertEqual(len(rail.calls), 3)

    def test_rf7_unapproved_execution_refused_and_inert_default(self):
        item = rq.enqueue_refund(self.conn, email='a@x.com',
                                 amount=5.0, transaction_id='sq-pay-1')
        rail = MockRail()
        # pending: no approval exists at all
        with self.assertRaises(PermissionError):
            rq.execute_item(self.conn, item['id'], rail=rail)
        # forged approval state with no batch record behind it
        self.conn.execute(
            "UPDATE refund_requests SET status = 'approved',"
            " batch_id = 999 WHERE id = ?", (item['id'],))
        self.conn.commit()
        with self.assertRaises(PermissionError):
            rq.execute_item(self.conn, item['id'], rail=rail)
        self.assertEqual(rail.calls, [])
        # inert default: the click records the approval, parks the
        # batch, and touches no rail
        self.conn.execute(
            "UPDATE refund_requests SET status = 'pending',"
            " batch_id = NULL WHERE id = ?", (item['id'],))
        self.conn.commit()
        self.assertFalse(rq.execution_enabled())
        self.assertIsNone(rq.get_rail())
        batch = rq.approve_all(self.conn, approved_by='owner')
        self.assertEqual(batch['execution_mode'], 'inert')
        self.assertEqual(batch['status'], 'approved')
        parked = rq.get_item(self.conn, item['id'])
        self.assertEqual(parked['status'], 'approved')
        self.assertEqual(parked['batch_id'], batch['batch_id'])
        with self.assertRaises(ValueError):
            rq.approve_all(self.conn, approved_by='')


class CanonicalSchemaTests(unittest.TestCase):
    def test_rf8_db_schema_carries_refund_tables(self):
        from db import init_schema, get_connection
        path = os.path.join(tempfile.mkdtemp(prefix='rf-schema-'),
                            't.db')
        init_schema(path)
        conn = get_connection(path)
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertIn('refund_requests', tables)
            self.assertIn('refund_batches', tables)
        finally:
            conn.close()


class RefundsBlueprintTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop('REFUND_EXECUTION_ENABLED', None)
        stub = types.ModuleType('app')
        stub._check_rate_limit = lambda key: True
        stub._admin_key_valid = (
            lambda req: (req.headers.get('X-Admin-Key') or '')
            == 'test-key')
        self._real_app = sys.modules.get('app')
        sys.modules['app'] = stub
        self._tmpdir = tempfile.mkdtemp(prefix='rf-bp-')
        self.db_path = os.path.join(self._tmpdir, 't.db')
        os.environ['SILVIUS_DB_PATH'] = self.db_path
        os.environ['ADMIN_API_KEY'] = 'test-key'
        from db import init_schema, get_connection
        init_schema(self.db_path)
        conn = get_connection(self.db_path)
        try:
            conn.execute(
                "INSERT INTO subscribers (email, plan, status,"
                " join_date) VALUES ('ada@example.com', 'Standard',"
                " 'active', '2026-12-01T00:00:00Z')")
            conn.commit()
        finally:
            conn.close()
        from flask import Flask
        from blueprints.refunds import refunds_bp
        app = Flask(__name__)
        app.register_blueprint(refunds_bp)
        self.client = app.test_client()
        self.hdr = {'X-Admin-Key': 'test-key'}

    def tearDown(self):
        if self._real_app is not None:
            sys.modules['app'] = self._real_app
        else:
            sys.modules.pop('app', None)
        os.environ.pop('SILVIUS_DB_PATH', None)
        os.environ.pop('ADMIN_API_KEY', None)

    def test_rf9_end_to_end(self):
        # the doors demand the key
        self.assertEqual(self.client.get('/admin/refunds').status_code,
                         401)
        self.assertEqual(
            self.client.get('/api/admin/refunds').status_code, 401)
        self.assertEqual(
            self.client.post('/api/admin/refunds/approve-all',
                             json={}).status_code, 401)

        intake = self.client.post('/api/admin/refunds/intake',
                                  headers=self.hdr, json={
                                      'email': 'ada@example.com',
                                      'amount': 9.99,
                                      'reason': 'charged twice',
                                      'transaction_id': 'sq-pay-1'})
        self.assertEqual(intake.status_code, 200)
        item = intake.get_json()['item']
        self.assertEqual(item['ref_no'], '#SIL-REF-0001')
        self.assertEqual(item['customer_no'], 'SLV-C-000001')

        digest = self.client.get('/api/admin/refunds/digest',
                                 headers=self.hdr).get_json()
        self.assertEqual(digest['count'], 1)
        self.assertEqual(digest['total'], 9.99)
        self.assertTrue(digest['line'].startswith('1 refund waiting'))

        page = self.client.get('/admin/refunds?key=test-key')
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'APPROVE ALL', page.data)
        self.assertIn(b'#SIL-REF-0001', page.data)
        self.assertIn(b'1 refund waiting', page.data)

        # strike a second item before the click; it is not executed
        second = self.client.post('/api/admin/refunds/intake',
                                  headers=self.hdr, json={
                                      'email': 'ada@example.com',
                                      'amount': 4.50,
                                      'transaction_id': 'sq-pay-2'})
        sid2 = second.get_json()['item']['id']
        removed = self.client.post(
            f'/api/admin/refunds/{sid2}/remove', headers=self.hdr,
            json={'removed_by': 'owner'})
        self.assertEqual(removed.get_json()['item']['status'],
                         'removed')

        # THE CLICK — inert by default: approval recorded, batch
        # parked, nothing executed
        batch = self.client.post('/api/admin/refunds/approve-all',
                                 headers=self.hdr,
                                 json={'approved_by': 'owner'})
        body = batch.get_json()['batch']
        self.assertEqual(body['item_count'], 1)
        self.assertEqual(body['execution_mode'], 'inert')
        queue = self.client.get('/api/admin/refunds',
                                headers=self.hdr).get_json()
        self.assertEqual(queue['count'], 0)  # nothing actionable left


if __name__ == '__main__':
    unittest.main()
