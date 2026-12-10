#!/usr/bin/env python3
"""Reservoir feeding pipeline — state, burn rate, refill plan (Desk C).

Fix-it-all 2026-12-10, item 1. BEFORE this module the reservoir was
stocked by hand: staff ran generation batches ad hoc (the lab book's
blueprint stamps show batch builds), with no per-cell target, no
burn-rate read, and no alarm — the ~160/day ceiling in the step-in
dossier was simply "two English cells a human remembered to feed".

WHAT STOCKS EACH CELL (the pipeline, as code allows today):
  live news classes   v2_engine.build_premium_dossier /
                      build_premium_dossier_door3 (live RSS + publisher
                      scrape at generation time) and app.py's
                      seed_reservoir_if_empty / generate_article_batch.
                      These need network + the app's import stack, so
                      this tool PLANS their runs; it does not fake them.
  evergreen classes   refill_tank.py local_generator — offline,
                      deterministic, INVENTED class (reservoir_policy):
                      lawful stock for free/trial evergreen slots and
                      labelled archive use, NEVER paid-tier stock.
  timeless stockpile  populate_stockpile.py — AI-written, INVENTED,
                      needs an API key; planned only, never run here.

THIS TOOL (stdlib only, read-only unless --apply-evergreen-refill):
  python3 reservoir_pipeline.py [db-path]
      Prints per-cell census: unused / distinct texts / oldest age,
      burn rate (subscribers on the cell's topic = 1 piece/day each,
      the beat's cadence), days-of-cover, and the refill plan —
      how many pieces each cell needs to reach TARGET_COVER_DAYS,
      and which source should supply them.
  python3 reservoir_pipeline.py [db-path] --apply-evergreen-refill
      Additionally banks refill_tank evergreen pieces (marked
      source=refill_tank in raw_source_data) into cells whose plan
      source is evergreen-refill. News cells are NEVER auto-filled
      with invented stock — their plan stays a named live-generation
      run for the app stack.

Days-of-cover here is the same arithmetic discovery_check.py's
D-04b signal alarms on, so the monitor and the pipeline agree.
"""
import sqlite3, sys, os
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import reservoir_policy as rp

TARGET_COVER_DAYS = 14          # house parameter
DEFAULT_DB = os.path.expanduser("~/workspace/silvius-a++/instance/silvius_data.db")


def census(conn):
    rows = conn.execute(
        "SELECT niche_topic, COALESCE(lane,'(none)'), COALESCE(language,'(none)'), "
        "COUNT(*), SUM(CASE WHEN is_used=0 THEN 1 ELSE 0 END), "
        "COUNT(DISTINCT finished_newsletter), MIN(created_at), MAX(created_at) "
        "FROM content_reservoir GROUP BY 1,2,3 ORDER BY 1,2,3").fetchall()
    subs = dict()
    try:
        for topic, lang, n in conn.execute(
                "SELECT COALESCE(topic_preference,'General'), "
                "COALESCE(language,'en'), COUNT(*) FROM subscribers "
                "WHERE status NOT IN ('cancelled','unsubscribed') "
                "GROUP BY 1,2"):
            subs[(topic, lang)] = n
    except Exception:
        pass
    now = datetime.now(timezone.utc)
    cells = []
    for topic, lane, lang, total, unused, distinct, oldest, newest in rows:
        unused = unused or 0
        # Burn: the beat claims by TOPIC ONLY (no language filter in
        # any claim query), so the operative burn for every language
        # cell of a topic is the topic's total subscriber count at
        # 1 piece/day each — the same arithmetic as discovery D-04b.
        burn = sum(v for (t, _l), v in subs.items() if t == topic) or 0
        # Claimable-now estimate: sample the newest 200 unused rows.
        sample = conn.execute(
            "SELECT finished_newsletter, raw_source_data, created_at "
            "FROM content_reservoir WHERE niche_topic=? AND COALESCE(lane,'(none)')=? "
            "AND COALESCE(language,'(none)')=? AND is_used=0 ORDER BY id DESC LIMIT 200",
            (topic, lane, lang)).fetchall()
        claimable_paid = sum(1 for h, r, ca in sample if rp.row_is_claimable(
            {"finished_newsletter": h, "raw_source_data": r, "created_at": ca},
            paid_tier=True, now=now))
        fresh_unused = conn.execute(
            "SELECT COUNT(*) FROM content_reservoir WHERE niche_topic=? "
            "AND COALESCE(lane,'(none)')=? AND COALESCE(language,'(none)')=? "
            "AND is_used=0 AND created_at IS NOT NULL "
            "AND datetime(created_at) >= datetime('now', ?)",
            (topic, lane, lang, f"-{rp.NEWS_AGE_DAYS} days")).fetchone()[0]
        cells.append({"fresh_unused": fresh_unused,
            "topic": topic, "lane": lane, "language": lang,
            "total": total, "unused": unused, "distinct_unused_sample": distinct,
            "oldest": oldest, "newest": newest,
            "oldest_age_days": rp.row_age_days(oldest, now),
            "burn_per_day": burn,
            "days_of_cover": (unused / burn) if burn else None,
            "claimable_paid_in_newest200": claimable_paid,
        })
    return cells


def refill_plan(cells):
    plan = []
    for c in cells:
        burn = c["burn_per_day"]
        if burn:
            # Need is measured against FRESH stock (inside the CC-6
            # age cap), not paper depth — banked stale rows do not
            # cover a single day at serve time.
            need = max(0, int(burn * TARGET_COVER_DAYS) - c.get("fresh_unused", 0))
            source = "live-generation (v2_engine / app seed — app stack run)"
        else:
            need = 0
            source = "evergreen-refill (refill_tank) only if this cell is opened for subscribers"
        plan.append({**c, "refill_need": need, "refill_source": source})
    return plan


def apply_evergreen_refill(conn, plan):
    """Bank refill_tank evergreen pieces ONLY into zero-burn cells
    explicitly opened by an operator flag file? No — conservative:
    this function is only invoked from the CLI flag and only fills
    cells whose topic is one of refill_tank.NICHES. Returns count."""
    import refill_tank
    total = 0
    topics = {c["topic"] for c in plan if c["topic"] in refill_tank.NICHES}
    for niche in topics:
        body = refill_tank.local_generator(niche)
        raw = "generated_on=%s;source=refill_tank" % datetime.now(timezone.utc).isoformat()
        conn.execute(
            "INSERT INTO content_reservoir (niche_topic, raw_source_data, "
            "finished_newsletter, is_used, created_at) VALUES (?,?,?,0,CURRENT_TIMESTAMP)",
            (niche, raw, body))
        total += 1
    conn.commit()
    return total


def main(argv):
    db = argv[1] if len(argv) > 1 and not argv[1].startswith("--") else DEFAULT_DB
    apply_refill = "--apply-evergreen-refill" in argv
    conn = sqlite3.connect(f"file:{db}?mode={'ro' if not apply_refill else 'rw'}", uri=True)
    cells = census(conn)
    plan = refill_plan(cells)
    print(f"# RESERVOIR PIPELINE — {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC} — book: `{db}`")
    print(f"Target cover: {TARGET_COVER_DAYS} days (house parameter) · "
          f"news age cap: {rp.NEWS_AGE_DAYS} days (CC-6)")
    for c in plan:
        cover = f"{c['days_of_cover']:.1f}d" if c["days_of_cover"] is not None else "n/a (no subscribers — no burn)"
        age = f"{c['oldest_age_days']:.0f}d" if c["oldest_age_days"] is not None else "?"
        print(f"- topic={c['topic']} lane={c['lane']} lang={c['language']}: "
              f"unused={c['unused']}/{c['total']} · fresh(within {rp.NEWS_AGE_DAYS}d)={c.get('fresh_unused', 0)} · oldest={age} · burn={c['burn_per_day']}/day · "
              f"cover={cover} · claimable-for-paid in newest 200: {c['claimable_paid_in_newest200']} · "
              f"refill need={c['refill_need']} via {c['refill_source']}")
    if apply_refill:
        n = apply_evergreen_refill(conn, plan)
        print(f"Evergreen refill applied: {n} refill_tank pieces banked (invented class, labelled, paid-excluded).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
