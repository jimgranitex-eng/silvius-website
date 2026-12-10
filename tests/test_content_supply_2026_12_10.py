"""
CC-6 + CC-7 tests (Fix-it-all Desk C, 2026-12-10).

CC-6: news claims are newest-first and age-capped (7d house
parameter); evergreen classes may stay banked; undated rows cannot
prove freshness and are not claimed as news.
CC-7: invented classes (v2 fallback, refill_tank, stockpile tidbits,
fixed Ribeye insert) are classified, stamped into the asset
registry record at gate time, excluded from paid-tier sends, and
labelled for other tiers; the fixed insert is retired in
v2_engine and strippable from banked stock.

Stdlib-only: this suite runs on the system python (no flask/bs4 in
this environment — the same gap that errors the app-importing
neighbouring suites).
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone, timedelta

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import reservoir_policy as rp

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
FRESH = (NOW - timedelta(days=1)).isoformat()
STALE = (NOW - timedelta(days=30)).isoformat()

NEWS_HTML = "<h2>Wire report</h2><p>Fresh reporting on the morning market session.</p>"
FALLBACK_HTML = ("<p>Initial telemetry suggests the Tech sector is experiencing "
                 "rapid paradigm shifts.</p><p>Field operatives are closely "
                 "monitoring key vectors to establish a baseline of current momentum.</p>")
REFILL_HTML = ("<h2>Culinary Arts &amp; Recipes - Practical Briefing</h2>"
               "<p>Start with one change you can apply this week. This briefing "
               "focuses on culinary arts &amp; recipes with clear, no-fluff guidance.</p>"
               "<p>Pick one measurable goal, execute for seven days, and keep notes.</p>")
RIBEYE_HTML = NEWS_HTML + '<div><h3>Espresso-Rubbed Winter Ribeye</h3><div><img src="x"></div><p>Sear.</p></div>'


def _rows(rows):
    def fetch(sql, params):
        return rows
    return fetch


class TestClassify(unittest.TestCase):
    def test_fallback_classified(self):
        self.assertEqual(rp.classify_piece(FALLBACK_HTML), rp.INVENTED_FALLBACK)

    def test_refill_classified_by_raw_marker(self):
        self.assertEqual(
            rp.classify_piece(NEWS_HTML, "generated_on=x;source=refill_tank"),
            rp.INVENTED_REFILL)

    def test_refill_classified_by_template(self):
        self.assertEqual(rp.classify_piece(REFILL_HTML), rp.INVENTED_REFILL)

    def test_stockpile_marker_classified(self):
        html = NEWS_HTML + "<!-- silvius-source-kind: invented-stockpile -->"
        self.assertEqual(rp.classify_piece(html), rp.INVENTED_STOCKPILE)

    def test_news_is_house_synthesis(self):
        self.assertEqual(rp.classify_piece(NEWS_HTML), "house-synthesis")

    def test_fixed_insert_detected_and_paid_invented(self):
        self.assertTrue(rp.contains_fixed_insert(RIBEYE_HTML))
        self.assertTrue(rp.piece_is_invented(RIBEYE_HTML))

    def test_labels_exist_for_invented(self):
        for kind in rp.INVENTED_KINDS:
            self.assertTrue(rp.label_for_piece(kind))
        self.assertIsNone(rp.label_for_piece("house-synthesis"))

    def test_strip_fixed_insert(self):
        out = rp.strip_fixed_insert("<p>lead</p><div><h3>Espresso-Rubbed Winter Ribeye</h3><div><img src='x'></div><p>Sear.</p></div><p>tail</p>")
        self.assertNotIn("Ribeye", out)
        self.assertIn("lead", out)
        self.assertIn("tail", out)


class TestClaim(unittest.TestCase):
    def _mk(self, rid, html, created, raw=None):
        return {"id": rid, "finished_newsletter": html,
                "raw_source_data": raw, "created_at": created}

    def test_newest_first(self):
        rows = [self._mk(9, NEWS_HTML, FRESH), self._mk(3, NEWS_HTML, FRESH)]
        got = rp.claim_one(_rows(rows), "General", now=NOW)
        self.assertEqual(got["id"], 9)  # rows arrive ORDER BY id DESC from SQL; claim takes first claimable

    def test_stale_news_not_claimed(self):
        rows = [self._mk(9, NEWS_HTML, STALE)]
        self.assertIsNone(rp.claim_one(_rows(rows), "General", now=NOW))

    def test_undated_news_not_claimed(self):
        rows = [self._mk(9, NEWS_HTML, None)]
        self.assertIsNone(rp.claim_one(_rows(rows), "General", now=NOW))

    def test_stale_skipped_for_fresh(self):
        rows = [self._mk(9, NEWS_HTML, STALE), self._mk(8, NEWS_HTML, FRESH)]
        got = rp.claim_one(_rows(rows), "General", now=NOW)
        self.assertEqual(got["id"], 8)

    def test_evergreen_refill_may_stay_banked(self):
        rows = [self._mk(9, REFILL_HTML, STALE, "source=refill_tank")]
        got = rp.claim_one(_rows(rows), "General", paid_tier=False, now=NOW)
        self.assertIsNotNone(got)

    def test_invented_excluded_for_paid(self):
        for html, raw in [(REFILL_HTML, "source=refill_tank"),
                          (FALLBACK_HTML, None), (RIBEYE_HTML, None)]:
            rows = [self._mk(9, html, FRESH, raw)]
            self.assertIsNone(
                rp.claim_one(_rows(rows), "General", paid_tier=True, now=NOW),
                f"paid claim must refuse {html[:40]}")

    def test_invented_allowed_labelled_for_free(self):
        rows = [self._mk(9, FALLBACK_HTML, FRESH)]
        got = rp.claim_one(_rows(rows), "General", paid_tier=False, now=NOW)
        self.assertIsNotNone(got)

    def test_paid_plan_detection(self):
        self.assertTrue(rp.paid_tier_for_plan("premium"))
        self.assertTrue(rp.paid_tier_for_plan("standard"))
        self.assertFalse(rp.paid_tier_for_plan("trial"))
        self.assertFalse(rp.paid_tier_for_plan(None))


class TestGateStamping(unittest.TestCase):
    """gate_for_send stamps source_kind and refuses invented for paid."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = sqlite3.connect(os.path.join(self.tmp.name, "t.db"))
        self.conn.row_factory = sqlite3.Row
        import asset_registry as ar
        ar.ensure_tables(self.conn)
        self.ar = ar

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_fallback_stamped_invented(self):
        ok, reason, asset_id = self.ar.gate_for_send(
            self.conn, "Silvius Intel: Tech", FALLBACK_HTML)
        self.assertTrue(ok, reason)
        row = self.conn.execute(
            "SELECT source_kind FROM asset_registry WHERE asset_id=?",
            (asset_id,)).fetchone()
        self.assertEqual(row[0], rp.INVENTED_FALLBACK)

    def test_fallback_refused_for_paid(self):
        ok, reason, asset_id = self.ar.gate_for_send(
            self.conn, "Silvius Intel: Tech", FALLBACK_HTML, paid_tier=True)
        self.assertFalse(ok)
        self.assertIn("CC-7", reason)
        acts = self.conn.execute(
            "SELECT COUNT(*) FROM asset_activity WHERE action='refused_invented_paid'"
        ).fetchone()[0]
        self.assertEqual(acts, 1)

    def test_news_stamped_house_and_paid_ok(self):
        ok, reason, asset_id = self.ar.gate_for_send(
            self.conn, "Silvius Intel: Tech", NEWS_HTML, paid_tier=True)
        self.assertTrue(ok, reason)
        row = self.conn.execute(
            "SELECT source_kind FROM asset_registry WHERE asset_id=?",
            (asset_id,)).fetchone()
        self.assertEqual(row[0], "house-synthesis")

    def test_ribeye_carrier_refused_for_paid(self):
        ok, reason, asset_id = self.ar.gate_for_send(
            self.conn, "Silvius Intel: Food", RIBEYE_HTML, paid_tier=True)
        self.assertFalse(ok)
        self.assertIn("CC-7", reason)


class TestV2EngineRetirement(unittest.TestCase):
    def test_no_ribeye_block_in_source(self):
        src = open(os.path.join(REPO_ROOT, "v2_engine.py")).read()
        # The heading may appear only in the retirement comment.
        body = "\n".join(
            line for line in src.splitlines()
            if "RETIRED" not in line)
        self.assertNotIn("Espresso-Rubbed Winter Ribeye", body)
        self.assertIn("invented-fallback", src)


if __name__ == "__main__":
    unittest.main()
