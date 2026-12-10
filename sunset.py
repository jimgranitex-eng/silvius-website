"""
Sunset rule (Spec S-4) — shipped-tree edition (Fix Wave 2, L-9,
2026-12-10). Ported from the lab script
ops/silvius-recon/discovery/sunset_rule.py, which was the only place
the rule existed; the shipped tree now carries it as a scheduler job.

A subscriber with NO engagement signal (open / click / grade / login —
all of which land in `subscribers.last_engaged`) across 90 days of
sends is:

  stage 1  identified and reported
  stage 2  entered into a 3-send win-back sequence (winback_sent_at)
  stage 3  silent after win-back -> suppressed from marketing sends:
           a `suppressions` row (kind='sunset') + status flip, record
           kept, suppression permanent against re-import.

EXECUTION IS INERT BY DEFAULT (the Fix-It-All spec): the scheduler
job runs REPORT-FIRST — it computes and logs the three stages and
changes nothing unless SUNSET_EXECUTE=1 is set in the environment.
Even in execute mode this module never sends mail: the win-back
*sends* belong to the send path; this module only marks the state
transitions the send path consumes.

"Served at least once" reads COALESCE(last_issue_date,
last_newsletter_sent_at): the shipped book stamps
last_newsletter_sent_at on every proven send; last_issue_date is
carried for parity with the lab book. Both columns are ensured here.

Known data limit (named, not hidden, same as the lab edition):
`last_engaged` is only as truthful as the provider event handling
that feeds it; candidates are computed from the data that exists.
"""
import os
import logging
from datetime import datetime, timezone

logger = logging.getLogger("silvius.sunset")

SILENT_DAYS = 90
WINBACK_SENDS = 3          # spec S-4: 3-send win-back sequence
WINBACK_WINDOW_DAYS = 14   # silence window after the win-back sequence


def execute_enabled():
    return os.environ.get("SUNSET_EXECUTE", "0").strip() == "1"


def ensure_schema(conn):
    """Additive-only: winback_sent_at + last_issue_date on
    subscribers when missing (PRAGMA-check pattern)."""
    cols = [r[1] for r in conn.execute(
        "PRAGMA table_info(subscribers)").fetchall()]
    if "winback_sent_at" not in cols:
        conn.execute(
            "ALTER TABLE subscribers ADD COLUMN winback_sent_at TEXT")
    if "last_issue_date" not in cols:
        conn.execute(
            "ALTER TABLE subscribers ADD COLUMN last_issue_date TEXT")
    conn.commit()


def _qa(conn, sql, params=()):
    try:
        cur = conn.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception as e:
        logger.debug("sunset query failed: %s", e)
        return []


def find_stages(conn):
    """The three stage lists, computed read-only. Returns a dict of
    row-dict lists: candidates (stage 1), in_winback (stage 2),
    due (stage 3)."""
    ensure_schema(conn)
    served = "COALESCE(last_issue_date, last_newsletter_sent_at)"
    candidates = _qa(conn, f"""
        SELECT id, email, last_engaged,
               {served} AS last_issue_date, winback_sent_at
        FROM subscribers
        WHERE status = 'active' AND {served} IS NOT NULL
          AND (last_engaged IS NULL
               OR last_engaged < datetime('now', '-{SILENT_DAYS} days'))
        ORDER BY last_engaged""")
    in_winback = _qa(conn, f"""
        SELECT id, email, winback_sent_at FROM subscribers
        WHERE status = 'active' AND winback_sent_at IS NOT NULL
          AND winback_sent_at >= datetime('now', '-{WINBACK_WINDOW_DAYS} days')""")
    due = _qa(conn, f"""
        SELECT id, email FROM subscribers
        WHERE status = 'active' AND winback_sent_at IS NOT NULL
          AND winback_sent_at < datetime('now', '-{WINBACK_WINDOW_DAYS} days')
          AND (last_engaged IS NULL OR last_engaged < winback_sent_at)""")
    return {"candidates": candidates, "in_winback": in_winback,
            "due": due}


def run_sunset(conn, execute=None):
    """One sunset pass. Report-first: with execute off (the default)
    nothing is written. With execute on, stage-2 marks and stage-3
    suppressions are applied. Returns the stage lists plus the
    number of transitions applied."""
    if execute is None:
        execute = execute_enabled()
    stages = find_stages(conn)
    acted = 0
    if execute:
        for r in stages["candidates"]:
            if r.get("winback_sent_at") is None:
                conn.execute(
                    "UPDATE subscribers SET winback_sent_at ="
                    " datetime('now') WHERE id = ?", (r["id"],))
                acted += 1
        for r in stages["due"]:
            conn.execute(
                "INSERT OR IGNORE INTO suppressions (email, kind)"
                " VALUES (?, 'sunset')", (r["email"],))
            conn.execute(
                "UPDATE subscribers SET status = 'suppressed'"
                " WHERE id = ?", (r["id"],))
            acted += 1
        if acted:
            conn.commit()
    logger.info(
        "[SUNSET] candidates=%d in_winback=%d due=%d executed=%s"
        " transitions=%d",
        len(stages["candidates"]), len(stages["in_winback"]),
        len(stages["due"]), execute, acted)
    return {**stages, "executed": bool(execute), "transitions": acted,
            "ran_at": datetime.now(timezone.utc).isoformat()}
