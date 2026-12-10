#!/usr/bin/env python3
"""Re-render pre-rendered reservoir stock to James's photo rule
(Fix-It-All Desk D, item 10 — the grading build fixed the rule for
NEW renders only; this is the path for the banked 1-photo stock).

Only UNUSED rows are touched; served stock is history and is never
rewritten. Idempotent.

Usage: python3 tools/rerender_reservoir.py [--db PATH] [--limit N] [--dry-run]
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
    ap.add_argument('--limit', type=int, default=None)
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()
    import customer_truth as ct
    conn = sqlite3.connect(args.db)
    try:
        print(ct.rerender_reservoir_stock(
            conn, limit=args.limit, dry_run=args.dry_run))
    finally:
        conn.close()


if __name__ == '__main__':
    main()
