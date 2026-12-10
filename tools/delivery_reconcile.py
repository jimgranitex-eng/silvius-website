#!/usr/bin/env python3
"""Delivery reconciliation — Assurance Pass 2026-12-10, Leg 4.

THE QUESTION this answers, per day: who SHOULD have received an issue, and
who PROVABLY did? Until this tool existed, nothing in the pipeline compared
the two sets — a subscriber skipped by a failed send, or mailed while
suppressed, was invisible until a customer complained (James's knocked-over
paper stack: the disorder is discovered by hand, at scale, by him).

Read-only. It never writes to the book. Evidence of a send is a
delivery_logs row with status 'sent' or 'simulated' on that date (the same
rows delivery_agent_send writes for every attempt). The DUE set is computed
from the subscribers book with the operative beat's own rules:

  - status NOT IN ('cancelled', 'unsubscribed')
  - joined on or before the date
  - trial not expired before the date
  - cadence: non-Starter plans are due daily; Starter is due only if no
    proven send in the previous 6 days (weekly cadence of record)

Outputs (JSON on stdout, optionally a file via --out):
  due / sent counts, missing (due, no proven send), unexpected (proven send
  to an address not due — including currently cancelled/unsubscribed),
  duplicates (same address + subject sent more than once that day).

Exit code: 0 = clean reconciliation; 1 = any missing/unexpected/duplicate;
2 = book unreadable. Dates are UTC, matching SQLite date('now') semantics
the beat itself uses.

Usage:
  python3 tools/delivery_reconcile.py [--db PATH] [--date YYYY-MM-DD] [--out report.json]
"""
import argparse
import datetime
import json
import os
import sqlite3
import sys

SENT_STATUSES = ("sent", "simulated")


def _rows(conn, query, params=()):
    conn.row_factory = sqlite3.Row
    return [dict(r) for r in conn.execute(query, params).fetchall()]


def reconcile(db_path, date_str):
    """Return the reconciliation dict for one UTC date (YYYY-MM-DD)."""
    if not os.path.isfile(db_path):
        return {"ok": False, "error": f"book not found: {db_path}", "date": date_str}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        # Proven sends on the date.
        sent_rows = _rows(
            conn,
            "SELECT target_email AS email, subject, COUNT(*) AS n FROM delivery_logs "
            "WHERE date(created_at) = date(?) AND status IN ('sent','simulated') "
            "AND target_email IS NOT NULL AND target_email != '' "
            "GROUP BY target_email, subject",
            (date_str,),
        )
        sent_by_email = {}
        duplicates = []
        for r in sent_rows:
            sent_by_email.setdefault(r["email"], 0)
            sent_by_email[r["email"]] += r["n"]
            if r["n"] > 1:
                duplicates.append({"email": r["email"], "subject": r["subject"], "count": r["n"]})
        sent_set = set(sent_by_email)

        # Sends in the 6 days before the date (Starter cadence window).
        prior_sent = {
            r["email"]
            for r in _rows(
                conn,
                "SELECT DISTINCT target_email AS email FROM delivery_logs "
                "WHERE date(created_at) >= date(?, '-6 days') AND date(created_at) < date(?) "
                "AND status IN ('sent','simulated') AND target_email IS NOT NULL",
                (date_str, date_str),
            )
        }

        subs = _rows(
            conn,
            "SELECT email, plan, status, join_date, trial_expires_at FROM subscribers "
            "WHERE email IS NOT NULL AND email != ''",
        )
        due = []
        suppressed_sent = []
        for s in subs:
            email = s["email"]
            status = str(s.get("status") or "").strip().lower()
            if status in ("cancelled", "unsubscribed"):
                if email in sent_set:
                    suppressed_sent.append(email)
                continue
            joined = str(s.get("join_date") or "")[:10]
            if joined and joined > date_str:
                continue
            exp = s.get("trial_expires_at")
            if exp and str(exp)[:10] < date_str:
                continue
            plan = str(s.get("plan") or "").strip().lower()
            if plan == "starter" and email in prior_sent:
                continue  # weekly cadence: served inside the last 6 days
            due.append(email)

        due_set = set(due)
        missing = sorted(due_set - sent_set)
        unexpected = sorted(sent_set - due_set - set(suppressed_sent))
        return {
            "ok": not (missing or unexpected or duplicates or suppressed_sent),
            "date": date_str,
            "due_count": len(due_set),
            "sent_count": len(sent_set),
            "missing": missing,
            "unexpected": unexpected,
            "suppressed_sent": sorted(suppressed_sent),
            "duplicates": duplicates,
        }
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Silvius delivery reconciliation (read-only)")
    ap.add_argument("--db", default=os.environ.get("SILVIUS_DB_PATH") or os.environ.get("DB_PATH")
                    or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "silvius_data.db"))
    ap.add_argument("--date", default=(datetime.datetime.utcnow() - datetime.timedelta(days=1)).strftime("%Y-%m-%d"),
                    help="UTC date to reconcile (default: yesterday)")
    ap.add_argument("--out", default=None, help="also write the JSON report to this path")
    args = ap.parse_args(argv)

    report = reconcile(args.db, args.date)
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        with open(args.out, "w") as f:
            f.write(text + "\n")
    if "error" in report:
        return 2
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
