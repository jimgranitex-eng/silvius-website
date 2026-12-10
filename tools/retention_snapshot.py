#!/usr/bin/env python3
"""Weekly retention snapshot job (Fix-It-All Desk D, item 9).

Freezes the current retention pair + LRH condition + silent-stayer
count into retention_snapshots. Wired in-app as the APScheduler job
'retention_snapshot' (Mon 06:20 UTC); this CLI is the standalone /
cron form of the same job.

Usage: python3 tools/retention_snapshot.py [--db PATH]
"""
import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', default=os.environ.get(
        'SILVIUS_DB_PATH', 'silvius_data.db'))
    args = ap.parse_args()
    import customer_truth as ct
    conn = sqlite3.connect(args.db)
    try:
        print(ct.take_retention_snapshot(conn))
    finally:
        conn.close()


if __name__ == '__main__':
    main()
