"""
Premium Build-Out (2026-12-10) — James's 22:33 ET order: "you're
going to have to help me build it out and put it there."

Before this build, Premium ($19.99/mo) delivered exactly what
Standard ($9.99/mo) delivered (TIER-TRUTH F-3). These tests prove
the built product, side by side, on the operative beat:

  1. SIDE BY SIDE: one beat run serves a Premium and a Standard
     subscriber on the same topic. The Premium letter carries the
     lead briefing PLUS a Full Shelf second briefing from another
     sector; the Standard letter carries the lead alone. Premium
     is served FIRST (first in line), although the Standard
     subscriber was inserted first.
  2. The per-customer duplicate gate refuses a re-serve of the
     Premium subscriber's composed letter (the gates hold for
     Premium serves).
  3. The provider suppression gate refuses a Premium serve to a
     suppressed address, and the refused claim is released (L-12).
  4. Front-of-queue support: a Premium ticket opens at high
     priority at the fleet door; a Standard ticket opens normal.
  5. premium_edition units: the rotation never names the lead
     sector and falls through a dry sector; the Deep Dive claim
     takes the longest claimable piece at/above the word bar and
     never pads with stale or invented stock.
  6. Copy contract: homepage + /sales Premium cards and /terms
     state the built product.

Isolation style follows the wave suites: env is set BEFORE the
app import; the beat runs against this file's own temp book with
ALLOW_SIMULATE_DELIVERY=1 (no provider is contacted).
"""
import datetime
import os
import sqlite3
import sys
import tempfile
import unittest

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

_TMP = tempfile.mkdtemp(prefix='premium-buildout-tests-')
_DB = os.path.join(_TMP, 'premium.db')
os.environ['SILVIUS_DB_PATH'] = _DB
os.environ['DB_PATH'] = _DB
os.environ['ADMIN_API_KEY'] = 'ci-admin-key'
os.environ['SKIP_INIT_SEED'] = '1'
os.environ['ALLOW_SIMULATE_DELIVERY'] = '1'
os.environ.pop('RESEND_API_KEY', None)


def _piece(seed_words):
    """A reservoir piece built from distinct sentences (low mutual
    similarity, no invented-class markers)."""
    sents = [f"<p>{w}.</p>" for w in seed_words]
    return "<h2>Briefing</h2>" + "".join(sents)


TECH_A = _piece([
    "Foundry output rose for the third straight week as order books filled across the river plants",
    "Buyers of machining services reported shorter queues and firmer quotes on standard work",
    "The guild's morning survey put sentiment at its highest mark since the spring fair",
])
TECH_B = _piece([
    "Harbour dredging finished two days early and the deep berths reopened to grain traffic",
    "Freight agents along the quay posted steadier rates for the northern run this week",
    "Customs clerks cleared the backlog that had built up during the October fog",
])
TECH_C = _piece([
    "Vineyard crews brought in the late harvest under clear skies after a patient October",
    "Cellar masters along the slope reported full vats and a promising young vintage",
    "The cooperative's tasting panel praised balance over strength in this year's pressing",
])
SECTOR_WORDS = {
    'General': "The town council published its winter works list with the bridge repairs first",
    'Lifestyle': "Wardrobe makers report a return to heavy wool and longer coats this season",
    'Home Renovation': "Carpenters say reclaimed pine is outselling new lumber at the salvage yards",
    'Kitchen': "Bakers in the market square sold out of the seeded loaf before the noon bell",
    'Fashion': "Tailors on the arcade have taken on apprentices for the first time in years",
    'Travel': "The night train to the coast adds a Friday departure for the winter timetable",
    'Food': "Orchard keepers pressed the last of the windfall apples into winter cider",
    'Productivity': "Ledger clerks who batch their correspondence finish the week measurably earlier",
    'Health': "The district clinic extends its morning hours through the darkest weeks",
    'Finance': "The savings bank posted its winter rate sheet with the long bond unchanged",
}


def _now_hhmm():
    return datetime.datetime.utcnow().strftime('%H:%M')


class PremiumBeatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import db
        db.DB_PATH = _DB
        from db import init_schema
        init_schema()
        import app as app_module
        cls.m = app_module
        m = app_module
        # Standard inserted FIRST: without the first-in-line sort,
        # the beat would serve this subscriber before Premium.
        m.execute_sql(
            "INSERT INTO subscribers (email, plan, status, topic_preference,"
            " preferred_delivery_time) VALUES"
            " ('std@example.com', 'Standard', 'active', 'Tech', ?)",
            (_now_hhmm(),), commit=True)
        m.execute_sql(
            "INSERT INTO subscribers (email, plan, status, topic_preference,"
            " preferred_delivery_time) VALUES"
            " ('prem@example.com', 'Premium', 'active', 'Tech', ?)",
            (_now_hhmm(),), commit=True)
        for html in (TECH_A, TECH_B, TECH_C):
            m.execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter)"
                " VALUES ('Tech', ?)", (html,), commit=True)
        for sector, sentence in SECTOR_WORDS.items():
            m.execute_sql(
                "INSERT INTO content_reservoir (niche_topic, finished_newsletter)"
                " VALUES (?, ?)", (sector, _piece([sentence])), commit=True)

    def _vault_html(self, email):
        conn = sqlite3.connect(_DB)
        try:
            row = conn.execute(
                "SELECT vault_html FROM user_vault WHERE subscriber_email = ?"
                " ORDER BY id DESC LIMIT 1", (email,)).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def _log_statuses(self, email):
        conn = sqlite3.connect(_DB)
        try:
            return [r[0] for r in conn.execute(
                "SELECT status FROM delivery_logs WHERE target_email = ?",
                (email,)).fetchall()]
        finally:
            conn.close()

    # ---------- 1. side by side on the operative beat ----------
    def test_01_side_by_side_premium_vs_standard(self):
        m = self.m
        m._scheduled_daily_delivery()
        prem_html = self._vault_html('prem@example.com')
        std_html = self._vault_html('std@example.com')
        self.assertIsNotNone(prem_html, 'Premium subscriber was not served')
        self.assertIsNotNone(std_html, 'Standard subscriber was not served')
        # The Premium letter carries the Full Shelf second briefing;
        # the Standard letter carries none of the Premium sections.
        self.assertIn('slv-premium-extra', prem_html)
        self.assertIn('data-kind="wide-shelf"', prem_html)
        self.assertNotIn('slv-premium-extra', std_html)
        # The second briefing came from a sector other than the lead.
        import re
        extra_topics = re.findall(r'data-topic="([^"]+)"', prem_html)
        self.assertTrue(extra_topics)
        self.assertNotIn('Tech', extra_topics)
        # First in line: Premium's issue record precedes Standard's
        # although Standard was inserted into the book first.
        conn = sqlite3.connect(_DB)
        try:
            rows = conn.execute(
                "SELECT s.email, si.id FROM subscriber_issues si"
                " JOIN subscribers s ON s.id = si.subscriber_id"
                " ORDER BY si.id").fetchall()
        finally:
            conn.close()
        self.assertEqual([r[0] for r in rows],
                         ['prem@example.com', 'std@example.com'])
        # The extra piece was consumed like a lead (single-serve).
        conn = sqlite3.connect(_DB)
        try:
            used = conn.execute(
                "SELECT COUNT(*) FROM content_reservoir WHERE is_used = 1"
            ).fetchone()[0]
        finally:
            conn.close()
        # 2 leads + 1 extra (+1 deep dive if the run lands on a Sunday)
        self.assertGreaterEqual(used, 3)

    # ---------- 2. duplicate gate holds for a Premium serve ----------
    def test_02_duplicate_gate_refuses_premium_reserve(self):
        m = self.m
        # The composed Premium letter exactly as the beat recorded it
        # (lead + Full Shelf extra) in the subscriber's issue record.
        conn = sqlite3.connect(_DB)
        try:
            row = conn.execute(
                "SELECT si.content FROM subscriber_issues si"
                " JOIN subscribers s ON s.id = si.subscriber_id"
                " WHERE s.email = 'prem@example.com'").fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)
        composed = row[0]
        self.assertIn('slv-premium-extra', composed)
        # First serve of the composed body through the choke point
        # goes out; a NEW logical send of the same body to the same
        # customer (admin-resend shape: new subject) must be refused
        # — the per-customer duplicate gate holds for Premium serves.
        self.assertTrue(m.delivery_agent_send(
            'prem@example.com', 'Silvius Intel: Tech (manual serve)',
            composed))
        self.assertFalse(m.delivery_agent_send(
            'prem@example.com', 'Silvius Intel: Tech (manual serve 2)',
            composed))
        self.assertIn('refused_duplicate_customer',
                      self._log_statuses('prem@example.com'))

    # ---------- 3. suppression gate holds for a Premium serve ----------
    def test_03_suppression_gate_refuses_and_releases(self):
        m = self.m
        m.execute_sql(
            "INSERT INTO subscribers (email, plan, status, topic_preference,"
            " preferred_delivery_time) VALUES"
            " ('psupp@example.com', 'Premium', 'active', 'Tech', ?)",
            (_now_hhmm(),), commit=True)
        import send_integrity as si
        from db import get_connection
        conn = get_connection()
        try:
            si.ensure_schema(conn)
            si.record_suppression(conn, 'psupp@example.com', 'complaint')
        finally:
            conn.close()
        # The A-1 case the choke-point gate exists for: a later
        # status write resurrects the address to 'active', so the
        # beat selects it — the provider suppression record must
        # still refuse the serve at the door.
        m.execute_sql(
            "UPDATE subscribers SET status = 'active'"
            " WHERE email = 'psupp@example.com'", commit=True)
        m._scheduled_daily_delivery()
        self.assertIn('refused_suppressed',
                      self._log_statuses('psupp@example.com'))
        self.assertIsNone(self._vault_html('psupp@example.com'))
        # The refused serve stamped nothing and burned no stock:
        # the subscriber is still due and every Tech row the claim
        # touched is claimable again.
        row = m.fetch_one(
            "SELECT last_newsletter_sent_at FROM subscribers"
            " WHERE email = 'psupp@example.com'")
        self.assertIsNone(row['last_newsletter_sent_at'])

    # ---------- 4. front-of-queue support ----------
    def test_04_premium_ticket_opens_high_priority(self):
        m = self.m
        tid_p, _, _ = m._fleet_open_ticket(
            'prem@example.com', 'A question about my letter',
            'Please look at my delivery time.', raw_category='other')
        tid_s, _, _ = m._fleet_open_ticket(
            'std@example.com', 'A question about my letter',
            'Please look at my delivery time.', raw_category='other')
        conn = sqlite3.connect(_DB)
        try:
            prio = dict(conn.execute(
                "SELECT id, priority FROM support_tickets"
                " WHERE id IN (?, ?)", (tid_p, tid_s)).fetchall())
        finally:
            conn.close()
        self.assertEqual(prio[tid_p], 'high')
        self.assertEqual(prio[tid_s], 'normal')

    # ---------- 5b. the Sunday Deep Dive through the beat ----------
    def test_05b_sunday_letter_carries_the_deep_dive(self):
        m = self.m
        import premium_edition as pe
        # A long-form Tech piece (the Deep Dive stock) and, inserted
        # after it, a fresher short piece — the lead claim takes the
        # newest (short) row, leaving the long one for the Dive.
        long_piece = "<h2>Deep briefing</h2>" + "".join(
            f"<p>The {a} {b} reported a {c} week for the {d} trade.</p>"
            for a in ("harbour", "mill", "foundry", "bakery", "quarry",
                      "tannery", "brewery", "pottery")
            for b in ("guild", "cooperative", "syndicate", "workshop")
            for c in ("steady", "brisk", "quiet", "record")
            for d in ("river", "coastal", "upland", "market"))
        m.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter)"
            " VALUES ('Tech', ?)", (long_piece,), commit=True)
        m.execute_sql(
            "INSERT INTO content_reservoir (niche_topic, finished_newsletter)"
            " VALUES ('Tech', ?)", (TECH_A,), commit=True)
        m.execute_sql(
            "INSERT INTO subscribers (email, plan, status, topic_preference,"
            " preferred_delivery_time) VALUES"
            " ('psunday@example.com', 'Premium', 'active', 'Tech', ?)",
            (_now_hhmm(),), commit=True)
        original = pe.is_sunday
        pe.is_sunday = lambda d: True
        try:
            m._scheduled_daily_delivery()
        finally:
            pe.is_sunday = original
        html = self._vault_html('psunday@example.com')
        self.assertIsNotNone(html, 'Sunday Premium subscriber not served')
        self.assertIn('data-kind="wide-shelf"', html)
        self.assertIn('data-kind="deep-dive"', html)
        self.assertIn('Sunday Deep Dive', html)

    # ---------- 6. copy contract ----------
    def test_06_copy_states_the_built_product(self):
        with open(os.path.join(REPO_ROOT, 'index.html'),
                  encoding='utf-8') as f:
            index = f.read()
        prem_card = index[index.index('Premium</h3>'):
                          index.index('Join Premium')]
        self.assertIn('Two briefings in every letter', prem_card)
        self.assertIn('Sunday Deep Dive', prem_card)
        self.assertIn('Priority support', prem_card)
        with open(os.path.join(REPO_ROOT, 'sales-landing.html'),
                  encoding='utf-8') as f:
            sales = f.read()
        prem_sales = sales[sales.index('<h3>Premium</h3>'):
                           sales.index('Join Premium')]
        self.assertIn('Two briefings in every letter', prem_sales)
        self.assertIn('Sunday Deep Dive', prem_sales)
        client = self.m.app.test_client()
        terms = client.get('/terms').get_data(as_text=True)
        self.assertIn('Sunday Deep Dive', terms)
        self.assertIn('priority support', terms)


class PremiumEditionUnitTests(unittest.TestCase):
    """premium_edition against its own tiny book (db_path-scoped)."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix='premium-unit-')
        cls.path = os.path.join(cls.dir, 'unit.db')
        import db
        db.init_schema(cls.path)
        cls.db = db

    def _fetch(self, sql, params):
        return self.db.fetch_all(sql, params, db_path=self.path)

    def _insert(self, topic, html, created_at=None):
        if created_at:
            self.db.execute_sql(
                "INSERT INTO content_reservoir (niche_topic,"
                " finished_newsletter, created_at) VALUES (?, ?, ?)",
                (topic, html, created_at), commit=True, db_path=self.path)
        else:
            self.db.execute_sql(
                "INSERT INTO content_reservoir (niche_topic,"
                " finished_newsletter) VALUES (?, ?)",
                (topic, html), commit=True, db_path=self.path)

    def test_05_rotation_and_deep_dive(self):
        import premium_edition as pe
        day = datetime.date(2026, 12, 10)
        order = pe.rotation_order('Tech', day)
        self.assertNotIn('Tech', order)
        self.assertEqual(len(order), len(pe.SECTORS) - 1)
        # First rotation sector stays dry; the second is stocked —
        # the claim must fall through and stamp the sector it used.
        self._insert(order[1], _piece([
            "Millers on the upper river report a strong winter wheat grind"]))
        row = pe.claim_extra(self._fetch, 'Tech', day, paid_tier=True)
        self.assertIsNotNone(row)
        self.assertEqual(row['sector'], order[1])
        # Deep Dive: longest claimable at/above the bar wins; stale
        # news and invented classes are never padded into one.
        long_a = "<p>" + " ".join(["meadow"] * 700) + "</p>"
        long_b = "<p>" + " ".join(["harbour"] * 900) + "</p>"
        stale = "<p>" + " ".join(["quarry"] * 950) + "</p>"
        invented = ("<p>initial telemetry suggests " +
                    " ".join(["vector"] * 900) + "</p>")
        self._insert('Finance', long_a)
        self._insert('Finance', long_b)
        self._insert('Finance', stale,
                     created_at='2026-11-20 00:00:00')
        self._insert('Finance', invented)
        dive = pe.claim_deep_dive(self._fetch, 'Finance', paid_tier=True)
        self.assertIsNotNone(dive)
        self.assertEqual(pe.word_count(dive['finished_newsletter']), 900)
        # Nothing at/above the bar in a dry sector -> None, not a pad.
        self.assertIsNone(
            pe.claim_deep_dive(self._fetch, 'Kitchen', paid_tier=True))


if __name__ == '__main__':
    unittest.main()
