"""Retention statistics — the Refund/Retention Metric (James's
order 2026-12-10 02:14 ET).

James's doctrine: every metric is a percentage PAIR (negative:
refunds % · positive: retained %) plus a TREND and a condition read
per LRH's statistics materials; retention is banded by tenure; the
silent stayer is a metric; the curve adjusts by (1) the customer's
review and (2) his silent retention.

  RS1  James's example (i): 10 refunds among 400 customers in a
       month -> the pair is 2.5% / 97.5%.
  RS2  James's example (ii): 100 customers, 30 refunds -> 30% / 70%.
  RS3  James's example (iii): 100 new/month + 30 refunds/month for
       three months, under both honest readings — the module's
       projection reproduces the report's tables exactly, including
       Reading B's equilibrium base and expected lifetime.
  RS4  James's 23rd scenario: a refund asked on the 23rd and
       executed that month counts in that month; executed the next
       month, it counts there — the figure follows the money.
  RS5  Tenure bands: the 3-day signup is 'not_yet'; Sally (joined
       72 months ago, still active) is a long stayer; a cancel at
       two months lands in the 'early' cancelled band.
  RS6  The silent stayer: active 30d+, no refund, no complaint.
       A refunder and a complainer of the same age are NOT silent
       stayers; a review (or none) changes nothing.
  RS7  The condition read: one reading = no condition (a single
       number is not a statistic); a level line is Emergency; an
       Emergency that persists becomes Danger; a one-week plunge
       is Danger by event; a slightly-up line is Normal; a
       slightly-up line maintained in a very high range is Power;
       a steeply falling line is Non-Existence.
  RS8  The review signal: stars average and tag pressure aggregate
       over the period.
  RS9  The digest: one line carrying the pair, the condition, the
       silent stayers — the shape consolidated reports carry.
"""
import os
import sqlite3
import sys
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import retention_stats as rs


def _bare_db():
    conn = sqlite3.connect(':memory:')
    conn.execute(
        "CREATE TABLE subscribers (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " email TEXT UNIQUE, plan TEXT, status TEXT, join_date TEXT,"
        " cancelled_at TEXT, cancel_reason TEXT,"
        " square_customer_id TEXT)")
    conn.execute(
        "CREATE TABLE revenue_ledger (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " email TEXT, amount REAL, currency TEXT, status TEXT,"
        " transaction_id TEXT, source TEXT, created_at TEXT)")
    conn.execute(
        "CREATE TABLE support_tickets (id INTEGER PRIMARY KEY"
        " AUTOINCREMENT, email TEXT, subject TEXT, category TEXT,"
        " escalated INTEGER DEFAULT 0, status TEXT DEFAULT 'open',"
        " created_at TEXT)")
    rs._ensure(conn)
    return conn


def _add_sub(conn, email, join_date, status='active', cancelled_at=None):
    cur = conn.execute(
        "INSERT INTO subscribers (email, plan, status, join_date,"
        " cancelled_at) VALUES (?, 'standard', ?, ?, ?)",
        (email, status, join_date, cancelled_at))
    return cur.lastrowid


def _add_refund(conn, sid, executed_at, requested_at=None, amount=9.99):
    conn.execute(
        "INSERT INTO refund_requests (ref_no, subscriber_id, amount,"
        " status, requested_at, executed_at) VALUES (?, ?, ?,"
        " 'executed', ?, ?)",
        (f'REF-T{sid}-{executed_at}', sid, amount,
         requested_at or executed_at, executed_at))


class TestWorkedExamples(unittest.TestCase):
    def test_rs1_ten_of_four_hundred(self):
        conn = _bare_db()
        ids = [_add_sub(conn, f'c{i}@x.test', '2026-10-15T00:00:00Z')
               for i in range(400)]
        for sid in ids[:10]:
            _add_refund(conn, sid, '2026-11-23T12:00:00Z')
        pair = rs.monthly_pair(conn, 2026, 11)
        self.assertEqual(pair['customers_served'], 400)
        self.assertEqual(pair['refunds'], 10)
        self.assertEqual(pair['refund_pct'], 2.5)
        self.assertEqual(pair['retained_pct'], 97.5)

    def test_rs2_thirty_of_one_hundred(self):
        conn = _bare_db()
        ids = [_add_sub(conn, f'c{i}@x.test', '2026-10-15T00:00:00Z')
               for i in range(100)]
        for sid in ids[:30]:
            _add_refund(conn, sid, '2026-11-10T12:00:00Z')
        pair = rs.monthly_pair(conn, 2026, 11)
        self.assertEqual(pair['refund_pct'], 30.0)
        self.assertEqual(pair['retained_pct'], 70.0)

    def test_rs3_projection_both_readings(self):
        cohort = rs.project_base(3, mode='cohort')
        self.assertEqual([r['end_base'] for r in cohort],
                         [70.0, 140.0, 210.0])
        self.assertTrue(all(r['refunds'] == 30.0 for r in cohort))
        base = rs.project_base(3, mode='base')
        self.assertEqual([r['end_base'] for r in base],
                         [70.0, 119.0, 153.3])
        self.assertEqual([r['refunds'] for r in base],
                         [30.0, 51.0, 65.7])
        self.assertEqual(rs.equilibrium_base(100, 0.30), 233.33)
        self.assertEqual(rs.expected_lifetime_months(0.30), 3.33)
        self.assertEqual(rs.expected_lifetime_months(0.60), 1.67)
        self.assertEqual(rs.expected_lifetime_months(0.80), 1.25)
        self.assertIsNone(rs.expected_lifetime_months(0.0))

    def test_rs4_the_23rd_counts_where_the_money_moves(self):
        conn = _bare_db()
        a = _add_sub(conn, 'a@x.test', '2026-10-01T00:00:00Z')
        b = _add_sub(conn, 'b@x.test', '2026-10-01T00:00:00Z')
        # Asked on the 23rd, executed on the 24th: November's figure.
        _add_refund(conn, a, '2026-11-24T09:00:00Z',
                    requested_at='2026-11-23T09:00:00Z')
        # Asked on the 23rd, executed Dec 1: December's figure.
        _add_refund(conn, b, '2026-12-01T09:00:00Z',
                    requested_at='2026-11-23T10:00:00Z')
        nov = rs.monthly_pair(conn, 2026, 11)
        dec = rs.monthly_pair(conn, 2026, 12)
        self.assertEqual(nov['refunds'], 1)
        self.assertEqual(dec['refunds'], 1)


class TestBandsAndSilence(unittest.TestCase):
    def setUp(self):
        self.conn = _bare_db()
        self.at = '2026-12-10T00:00:00Z'
        # Sally: joined 72 months ago, still a customer.
        self.sally = _add_sub(self.conn, 'sally@x.test',
                              '2020-12-10T00:00:00Z')
        # A 3-day signup: not yet a customer.
        _add_sub(self.conn, 'new@x.test', '2026-12-07T00:00:00Z')
        # Cancelled at two months.
        _add_sub(self.conn, 'gone@x.test', '2026-10-01T00:00:00Z',
                 status='cancelled', cancelled_at='2026-12-01T00:00:00Z')
        # Active 90 days, but refunded once: not silent.
        self.refunder = _add_sub(self.conn, 'ref@x.test',
                                 '2026-09-11T00:00:00Z')
        _add_refund(self.conn, self.refunder, '2026-10-05T00:00:00Z')
        # Active 90 days, but complained: not silent.
        self.complainer = _add_sub(self.conn, 'angry@x.test',
                                   '2026-09-11T00:00:00Z')
        self.conn.execute(
            "INSERT INTO support_tickets (email, category, escalated)"
            " VALUES ('angry@x.test', 'complaint', 0)")

    def test_rs5_tenure_bands(self):
        bands = rs.tenure_bands(self.conn, at=self.at)
        self.assertEqual(bands['active']['long_stayer'], 1)
        self.assertEqual(bands['active']['not_yet'], 1)
        self.assertEqual(bands['cancelled_by_band']['early'], 1)

    def test_rs6_silent_stayers(self):
        out = rs.silent_stayers(self.conn, at=self.at)
        self.assertIn(self.sally, out['subscriber_ids'])
        self.assertNotIn(self.refunder, out['subscriber_ids'])
        self.assertNotIn(self.complainer, out['subscriber_ids'])
        self.assertEqual(out['complaint_signal'], 'measured')
        self.assertEqual(out['count'], 1)


def _series(values):
    return [{'week_start': f'2026-11-{2 + 7 * i:02d}',
             'retained_pct': v, 'refund_pct': None,
             'customers_served': 100, 'refunds': 0}
            for i, v in enumerate(values)]


class TestConditionRead(unittest.TestCase):
    def test_rs7_one_reading_is_not_a_statistic(self):
        out = rs.assign_condition(_series([97.5]))
        self.assertIsNone(out['condition'])

    def test_rs7_level_is_emergency(self):
        out = rs.assign_condition(_series([97.5, 97.5, 97.5]))
        self.assertEqual(out['condition'], 'Emergency')

    def test_rs7_emergency_too_long_is_danger(self):
        out = rs.assign_condition(_series([70.0, 70.0, 70.0, 70.0, 70.0]))
        self.assertEqual(out['condition'], 'Danger')

    def test_rs7_one_week_plunge_is_danger(self):
        out = rs.assign_condition(_series([97.0, 97.0, 90.0, 90.0]))
        self.assertEqual(out['condition'], 'Danger')

    def test_rs7_slightly_up_is_normal(self):
        out = rs.assign_condition(_series([90.0, 90.5, 91.0, 91.5]))
        self.assertEqual(out['condition'], 'Normal')

    def test_rs7_high_range_maintained_is_power(self):
        out = rs.assign_condition(
            _series([96.0, 96.4, 96.8, 97.2, 97.6]))
        self.assertEqual(out['condition'], 'Power')

    def test_rs7_steeply_down_is_nonexistence(self):
        out = rs.assign_condition(_series([98.0, 94.0, 90.0, 86.0]))
        self.assertEqual(out['condition'], 'Non-Existence')

    def test_rs7_steep_rise_not_maintained_is_affluence(self):
        out = rs.assign_condition(_series([80.0, 84.0, 88.0, 92.0]))
        self.assertEqual(out['condition'], 'Affluence')


class TestReviewSignalAndDigest(unittest.TestCase):
    def test_rs8_review_signal(self):
        conn = _bare_db()
        sid = _add_sub(conn, 'g@x.test', '2026-10-01T00:00:00Z')
        # Seed the grades table directly: record_grade rightly
        # refuses grades with no delivery proof (its own suite covers
        # that); this suite tests the stats read over the table.
        import json
        for stars, liked, tags, at in (
                (5, 1, ['style_liked'], '2026-11-05T00:00:00Z'),
                (2, 0, ['too_long', 'photo_disliked'],
                 '2026-11-06T00:00:00Z')):
            conn.execute(
                "INSERT INTO issue_grades (subscriber_id, stars,"
                " liked, tags, created_at) VALUES (?, ?, ?, ?, ?)",
                (sid, stars, liked, json.dumps(tags), at))
        sig = rs.review_signal(conn, '2026-11-01', '2026-12-01')
        self.assertEqual(sig['grades'], 2)
        self.assertEqual(sig['avg_stars'], 3.5)
        self.assertEqual(sig['negative_tag_pressure'],
                         {'too_long': 1, 'photo_disliked': 1})

    def test_rs9_digest_line(self):
        conn = _bare_db()
        ids = [_add_sub(conn, f'c{i}@x.test', '2026-10-15T00:00:00Z')
               for i in range(400)]
        for sid in ids[:10]:
            _add_refund(conn, sid, '2026-12-05T12:00:00Z')
        out = rs.digest(conn, at='2026-12-10T00:00:00Z')
        self.assertEqual(out['pair']['refund_pct'], 2.5)
        self.assertTrue(out['line'].startswith('Retention 97.5%'))
        self.assertIn('silent stayers', out['line'])


if __name__ == '__main__':
    unittest.main()
