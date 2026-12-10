"""Numbering + CRM synchrony (James's order 2026-12-10 01:06 ET).

Covers customer_crm.py on a bare sqlite DB (the module's own
discipline — connection in, no app imports):
  N1  customer numbers: sequential SLV-C-######, stable, idempotent,
      backfill in id order.
  N2  piece-issue registry: one GLOBAL issue number per piece, keyed
      by asset ID; the release stamp is the first release and survives
      re-sends; recipient counting.
  N3  the stamp line carries every element of James's list that exists
      at send time (issue · asset · customer · transaction · date/time).
  N4  the 30-day cycle: signup opens cycle 1 (due = start + 30d); a
      recharge closes it 'renewed' under its tx, opens cycle 2, stamps
      the revenue-ledger row with the cycle it paid for, and lands the
      payment FACT (figure + date, no card data) on the timeline.
  N5  the retention read: customer_history returns cycles + events.
  N6  the card guard: a Luhn-valid card number in inbound text is
      detected and redacted; the discard event records NO digits; a
      Luhn-invalid digit string (an order number) is left untouched.
  N7  db.py canonical schema carries the new tables/columns.
"""
import os
import sqlite3
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import customer_crm as crm

# The payments industry's public test number (Visa's documented test
# PAN) — Luhn-valid by design, belongs to no one.
TEST_PAN = '4242 4242 4242 4242'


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
    conn.commit()
    return conn


def _add_sub(conn, email):
    cur = conn.execute(
        "INSERT INTO subscribers (email, plan, status, join_date)"
        " VALUES (?, 'Standard', 'active', '2026-12-01T00:00:00Z')",
        (email,))
    conn.commit()
    return cur.lastrowid


class NumberingCrmTests(unittest.TestCase):
    def setUp(self):
        self.conn = _bare_db()

    def tearDown(self):
        self.conn.close()

    def test_n1_customer_numbers(self):
        a = _add_sub(self.conn, 'a@example.com')
        b = _add_sub(self.conn, 'b@example.com')
        self.assertEqual(crm.assign_customer_no(self.conn, a), 'SLV-C-000001')
        self.assertEqual(crm.assign_customer_no(self.conn, b), 'SLV-C-000002')
        # stable + idempotent
        self.assertEqual(crm.assign_customer_no(self.conn, a), 'SLV-C-000001')
        c = _add_sub(self.conn, 'c@example.com')
        self.assertEqual(crm.backfill_customer_numbers(self.conn), 1)
        self.assertEqual(crm.assign_customer_no(self.conn, c), 'SLV-C-000003')

    def test_n2_piece_issue_registry(self):
        first = crm.register_piece_issue(
            self.conn, 'SLV-A-000101', subject='Morning Brief',
            released_at='2026-12-10T06:30:00Z')
        self.assertTrue(first['created'])
        self.assertEqual(first['issue_no'], 1)
        again = crm.register_piece_issue(
            self.conn, 'SLV-A-000101', subject='Morning Brief',
            released_at='2026-12-10T09:00:00Z')
        self.assertFalse(again['created'])
        self.assertEqual(again['issue_no'], 1)
        self.assertEqual(again['released_at'], '2026-12-10T06:30:00Z')
        second = crm.register_piece_issue(
            self.conn, 'SLV-A-000102', subject='Evening Brief',
            released_at='2026-12-10T18:30:00Z')
        self.assertEqual(second['issue_no'], 2)
        crm.note_piece_recipient(self.conn, 'SLV-A-000101')
        crm.note_piece_recipient(self.conn, 'SLV-A-000101')
        row = self.conn.execute(
            "SELECT recipient_count FROM piece_issues WHERE asset_id = ?",
            ('SLV-A-000101',)).fetchone()
        self.assertEqual(row[0], 2)
        self.assertEqual(crm.format_issue_no(1), 'SLV-ISSUE-0001')

    def test_n3_stamp_line(self):
        sid = _add_sub(self.conn, 'stamp@example.com')
        stamp = crm.piece_stamp(self.conn, 'SLV-A-000777',
                                subscriber_id=sid,
                                at='2026-12-10T06:30:00Z')
        stamp['transaction_id'] = 'sq-tx-123'
        line = crm.render_stamp_line(stamp)
        for needle in ('SLV-ISSUE-0001', 'SLV-A-000777', 'SLV-C-000001',
                       'sq-tx-123', '2026-12-10', '06:30:00'):
            self.assertIn(needle, line)

    def test_n4_cycle_and_recharge(self):
        sid = _add_sub(self.conn, 'cycle@example.com')
        c1 = crm.open_cycle(self.conn, sid, start_at='2026-12-01T00:00:00Z',
                            plan='Standard')
        self.assertEqual(c1['cycle_no'], 1)
        self.assertEqual(c1['cycle_due'], '2026-12-31T00:00:00Z')
        # James's example: he recharges $10 at the turn of the cycle.
        self.conn.execute(
            "INSERT INTO revenue_ledger (subscriber_id, customer_email,"
            " amount, status, transaction_id, source)"
            " VALUES (?, 'cycle@example.com', 10.0, 'paid', 'sq-tx-999',"
            " 'square')", (sid,))
        self.conn.commit()
        out = crm.record_recharge(self.conn, sid, 10.0, 'sq-tx-999',
                                  at='2026-12-31T00:00:00Z')
        self.assertEqual(out['paid_cycle'], 1)
        self.assertEqual(out['next_cycle'], 2)
        self.assertEqual(out['next_due'], '2027-01-30T00:00:00Z')
        row = self.conn.execute(
            "SELECT status, closing_tx FROM customer_cycles"
            " WHERE subscriber_id = ? AND cycle_no = 1", (sid,)).fetchone()
        self.assertEqual(row, ('renewed', 'sq-tx-999'))
        stamped = self.conn.execute(
            "SELECT cycle_no FROM revenue_ledger WHERE transaction_id = ?",
            ('sq-tx-999',)).fetchone()
        self.assertEqual(stamped[0], 1)
        facts = self.conn.execute(
            "SELECT amount, ref FROM customer_events WHERE subscriber_id = ?"
            " AND event_type = 'payment_fact'", (sid,)).fetchall()
        self.assertEqual(facts, [(10.0, 'sq-tx-999')])

    def test_n5_history_read(self):
        sid = _add_sub(self.conn, 'hist@example.com')
        crm.open_cycle(self.conn, sid, start_at='2026-12-01T00:00:00Z')
        crm.record_event(self.conn, sid, 'touch', ref='#SIL-DSP-0007',
                         note='billing question answered')
        hist = crm.customer_history(self.conn, sid)
        self.assertEqual(hist['customer_no'], 'SLV-C-000001')
        self.assertEqual(len(hist['cycles']), 1)
        types = [e['event_type'] for e in hist['events']]
        self.assertEqual(types, ['cycle_opened', 'touch'])

    def test_n6_card_guard(self):
        sid = _add_sub(self.conn, 'card@example.com')
        text = f'my card is {TEST_PAN} please update it'
        found, redacted = crm.scan_for_card_data(text)
        self.assertEqual(found, 1)
        self.assertNotIn('4242', redacted)
        # an order-number-shaped string that fails Luhn is untouched
        found2, same = crm.scan_for_card_data('order 1234 5678 9012 3456 ok')
        self.assertEqual(found2, 0)
        self.assertEqual(same, 'order 1234 5678 9012 3456 ok')
        # the discard event itself stores no digits
        n, _ = crm.intake_card_guard(self.conn, sid, text, source='email')
        self.assertEqual(n, 1)
        note = self.conn.execute(
            "SELECT note FROM customer_events WHERE event_type ="
            " 'card_data_discarded'").fetchone()[0]
        self.assertNotIn('4242', note)
        self.assertIn('Square', note)
        # and a note written to the CRM can never smuggle digits in
        crm.record_event(self.conn, sid, 'touch', note=f'he pasted {TEST_PAN}')
        stored = self.conn.execute(
            "SELECT note FROM customer_events WHERE event_type = 'touch'"
        ).fetchone()[0]
        self.assertNotIn('4242', stored)


class CanonicalSchemaTests(unittest.TestCase):
    def test_n7_db_schema_carries_crm(self):
        from db import init_schema, get_connection
        path = os.path.join(tempfile.mkdtemp(prefix='crm-schema-'), 't.db')
        init_schema(path)
        conn = get_connection(path)
        try:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'")}
            for t in ('crm_counters', 'piece_issues', 'customer_cycles',
                      'customer_events'):
                self.assertIn(t, tables)
            sub_cols = {r[1] for r in conn.execute(
                "PRAGMA table_info(subscribers)")}
            self.assertIn('customer_no', sub_cols)
            led_cols = {r[1] for r in conn.execute(
                "PRAGMA table_info(revenue_ledger)")}
            self.assertIn('cycle_no', led_cols)
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
