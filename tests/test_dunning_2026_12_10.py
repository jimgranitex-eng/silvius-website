"""Dunning loop — Fix-It-All Desk A (James's order 2026-12-10 08:18 ET;
scenarios 2.1/2.2, probable failures P-01/P-02).

The hole: the webhook legs mark a failed payment past_due (proven)
and then NOTHING follows up. This suite covers dunning.py end to end
with the execution flag OFF (the shipped state): the state machine,
the schedule, the copy, and the ticket escalation all run as
SIMULATED sends — no mailer is ever invoked. A second class flips
the flag ON with a mock mailer to prove the live path and its
guardrail.

  D1  a failed payment opens one case (grace = failure + 10d);
      a retried webhook does not duplicate or restart it.
  D2  the immediate step fires at failure, as a simulated send,
      carrying the S04 copy: where things stand, the no-blame line,
      the Square self-serve update path, the grace date — and never
      asking for card numbers.
  D3  day-3 / day-7 steps fire on schedule and only once; nothing
      fires early.
  D4  escalation happens ONLY after the sequence exhausts: at the
      grace deadline, a pre-filled #SIL-BIL-0001 ticket opens; no
      ticket exists before it.
  D5  a subscriber who pays (status leaves past_due) resolves the
      case mid-sequence: no further sends, no escalation ever.
  D6  resolve_for_subscriber (the webhook success hook) closes the
      case by email as well as by id.
  D7  flag ON + mock mailer: sends go live through the mailer;
      flag ON + no mailer raises RailInertError (never a fake send).
  D8  the pre-expiry notice (2.2 / P-02) records once per
      subscriber + expiry label, simulated while the flag is off.
  D9  db.py canonical schema carries the dunning tables.
  D10 the digest line reports states + simulated/live send counts.
"""
import os
import sqlite3
import sys
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import dunning

T0 = '2026-12-10T05:00:00Z'


def _bare_db():
    conn = sqlite3.connect(':memory:')
    conn.execute(
        "CREATE TABLE subscribers (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " email TEXT UNIQUE, plan TEXT, status TEXT, join_date TEXT,"
        " square_customer_id TEXT)")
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


def _add_sub(conn, email, status='past_due'):
    cur = conn.execute(
        "INSERT INTO subscribers (email, plan, status, join_date)"
        " VALUES (?, 'Standard', ?, '2026-12-01T00:00:00Z')",
        (email, status))
    conn.commit()
    return cur.lastrowid


class MockMailer:
    def __init__(self):
        self.calls = []

    def __call__(self, email, subject, body):
        self.calls.append({'email': email, 'subject': subject,
                           'body': body})
        return True


class DunningInertTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop('DUNNING_EXECUTION_ENABLED', None)
        os.environ.pop('SQUARE_CARD_UPDATE_URL', None)
        self.conn = _bare_db()
        self.sid = _add_sub(self.conn, 'ada@example.com')

    def tearDown(self):
        self.conn.close()

    def _case(self):
        return dunning.start_case(
            self.conn, email='ada@example.com', subscriber_id=self.sid,
            payment_id='sq-pay-1', event_id='evt-1', source='square',
            failed_at=T0)

    def test_d1_case_opens_once_with_grace(self):
        case = self._case()
        self.assertEqual(case['state'], 'active')
        self.assertEqual(case['grace_deadline'], '2026-12-20T05:00:00Z')
        self.assertEqual(case['customer_no'], 'SLV-C-000001')
        again = self._case()
        self.assertEqual(again['id'], case['id'])
        n = self.conn.execute(
            "SELECT COUNT(*) FROM dunning_cases").fetchone()[0]
        self.assertEqual(n, 1)

    def test_d2_immediate_simulated_with_s04_copy(self):
        self._case()
        out = dunning.run_due(self.conn, now=T0)
        self.assertEqual(len(out['sent']), 1)
        send = out['sent'][0]
        self.assertEqual(send['kind'], 'immediate')
        self.assertEqual(send['mode'], 'simulated')
        self.assertEqual(send['status'], 'simulated')
        row = self.conn.execute(
            "SELECT subject, body FROM dunning_sends").fetchone()
        subject, body = row
        self.assertIn("didn't go through", body)
        self.assertIn('Banks decline cards for lots of reasons', body)
        self.assertIn('December 20, 2026', body)
        self.assertIn(dunning.card_update_url(), body)
        self.assertIn('never take card numbers', body)
        self.assertNotIn('card number,', body.lower().replace(
            'never take card numbers', ''))

    def test_d3_steps_on_schedule_once_only(self):
        self._case()
        dunning.run_due(self.conn, now='2026-12-12T05:00:00Z')
        kinds = [s['kind'] for s in dunning.list_sends(self.conn)]
        self.assertEqual(kinds, ['immediate'])
        out = dunning.run_due(self.conn, now='2026-12-13T05:00:00Z')
        self.assertEqual([s['kind'] for s in out['sent']], ['day3'])
        out = dunning.run_due(self.conn, now='2026-12-17T05:00:00Z')
        self.assertEqual([s['kind'] for s in out['sent']], ['day7'])
        out = dunning.run_due(self.conn, now='2026-12-18T05:00:00Z')
        self.assertEqual(out['sent'], [])
        kinds = [s['kind'] for s in dunning.list_sends(self.conn)]
        self.assertEqual(kinds, ['immediate', 'day3', 'day7'])

    def test_d4_escalation_only_after_exhaustion(self):
        case = self._case()
        dunning.run_due(self.conn, now='2026-12-19T05:00:00Z')
        n = self.conn.execute(
            "SELECT COUNT(*) FROM support_tickets").fetchone()[0]
        self.assertEqual(n, 0)
        self.assertEqual(dunning.get_case(self.conn, case['id'])['state'],
                         'active')
        out = dunning.run_due(self.conn, now='2026-12-20T05:00:00Z')
        self.assertEqual(out['escalated_case_ids'], [case['id']])
        done = dunning.get_case(self.conn, case['id'])
        self.assertEqual(done['state'], 'escalated')
        self.assertEqual(done['ticket_ref'], '#SIL-BIL-0001')
        row = self.conn.execute(
            "SELECT category, queue, escalate_reason FROM"
            " support_tickets").fetchone()
        self.assertEqual(row, ('billing', 'billing',
                               'dunning_exhausted'))
        # Escalation is terminal for the sequence: no re-escalation.
        out = dunning.run_due(self.conn, now='2026-12-25T05:00:00Z')
        self.assertEqual(out['escalated_case_ids'], [])

    def test_d5_payment_mid_sequence_resolves_no_escalation(self):
        case = self._case()
        dunning.run_due(self.conn, now=T0)
        self.conn.execute(
            "UPDATE subscribers SET status = 'active' WHERE id = ?",
            (self.sid,))
        self.conn.commit()
        out = dunning.run_due(self.conn, now='2026-12-21T05:00:00Z')
        self.assertEqual(out['resolved_case_ids'], [case['id']])
        self.assertEqual(out['escalated_case_ids'], [])
        self.assertEqual(out['sent'], [])
        self.assertEqual(dunning.get_case(self.conn, case['id'])['state'],
                         'resolved')
        n = self.conn.execute(
            "SELECT COUNT(*) FROM support_tickets").fetchone()[0]
        self.assertEqual(n, 0)

    def test_d6_resolve_for_subscriber_by_email(self):
        case = self._case()
        closed = dunning.resolve_for_subscriber(
            self.conn, email='ada@example.com', at=T0)
        self.assertEqual([c['id'] for c in closed], [case['id']])
        self.assertEqual(closed[0]['state'], 'resolved')
        self.assertEqual(closed[0]['resolution'], 'payment_succeeded')

    def test_d8_pre_expiry_notice_once(self):
        rec = dunning.send_pre_expiry_notice(
            self.conn, email='ada@example.com', subscriber_id=self.sid,
            expiry_label='2027-01', at=T0)
        self.assertEqual(rec['status'], 'simulated')
        again = dunning.send_pre_expiry_notice(
            self.conn, email='ada@example.com', subscriber_id=self.sid,
            expiry_label='2027-01', at=T0)
        self.assertIsNone(again)
        row = self.conn.execute(
            "SELECT subject, body FROM dunning_sends"
            " WHERE kind = 'pre_expiry'").fetchone()
        self.assertIn('expires soon', row[0].lower())
        self.assertIn('reaches its expiry', row[1])
        self.assertIn('never take card numbers', row[1])

    def test_d9_db_schema_carries_tables(self):
        import db as db_module
        self.assertIn('dunning_cases', db_module.CANONICAL_TABLES)
        self.assertIn('dunning_sends', db_module.CANONICAL_TABLES)

    def test_d10_digest(self):
        self._case()
        dunning.run_due(self.conn, now=T0)
        d = dunning.digest(self.conn)
        self.assertEqual(d['counts']['active'], 1)
        self.assertEqual(d['sends_simulated'], 1)
        self.assertEqual(d['sends_sent'], 0)
        self.assertIn('dunning:', d['line'])


class DunningLiveGuardTests(unittest.TestCase):
    def setUp(self):
        os.environ['DUNNING_EXECUTION_ENABLED'] = '1'
        self.conn = _bare_db()
        self.sid = _add_sub(self.conn, 'live@example.com')
        dunning.start_case(
            self.conn, email='live@example.com',
            subscriber_id=self.sid, payment_id='sq-pay-9',
            failed_at=T0)

    def tearDown(self):
        os.environ.pop('DUNNING_EXECUTION_ENABLED', None)
        self.conn.close()

    def test_d7a_flag_on_mock_mailer_sends_live(self):
        mailer = MockMailer()
        out = dunning.run_due(self.conn, now=T0, mailer=mailer)
        self.assertEqual(len(mailer.calls), 1)
        self.assertEqual(out['sent'][0]['mode'], 'live')
        self.assertEqual(out['sent'][0]['status'], 'sent')

    def test_d7b_flag_on_no_mailer_raises(self):
        # With the flag on but NO mailer wired anywhere (production
        # mailer unavailable), the runner refuses rather than
        # recording a fake live send.
        orig = dunning.get_mailer
        dunning.get_mailer = lambda: None
        try:
            with self.assertRaises(dunning.RailInertError):
                dunning.run_due(self.conn, now=T0, mailer=None)
        finally:
            dunning.get_mailer = orig


if __name__ == '__main__':
    unittest.main(verbosity=2)
