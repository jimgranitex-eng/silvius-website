#!/usr/bin/env python3
"""Seed the LIVE book's reservoir from the lab reservoir (L-11).

The live book held 4 articles against the lab's ~12,800. This client
moves finished, unused lab stock into the live book through the
admin endpoint POST /api/admin/reservoir/import (admin-key only,
exact-text dedupe on the server side).

DRY-RUN BY DEFAULT: without --execute it only counts and samples
what WOULD move. Execution requires:
  --execute
  SILVIUS_ADMIN_KEY env var (the live book's ADMIN_API_KEY — James's
  Step-2 paste; never a command-line argument, never printed)

Usage:
  seed_live_reservoir.py [--source-db PATH] [--base-url URL]
                         [--limit N] [--batch 100] [--execute]

After an execute run it verifies through GET /api/system-status
(admin view) and prints the before/after reservoir totals.
"""
import argparse
import json
import os
import sqlite3
import sys
import urllib.request

DEFAULT_SOURCE = os.path.expanduser(
    "~/workspace/silvius-a++/instance/silvius_data.db")
DEFAULT_BASE = "https://silvius.world"


def read_stock(source_db, limit):
    """Newest unused stock, balanced across topics: the refill waves
    wrote the book topic-by-topic, so a plain newest-first read would
    seed the live tank with two or three topics only. Each topic
    contributes up to an equal share of the limit, newest first."""
    conn = sqlite3.connect(f"file:{source_db}?mode=ro", uri=True)
    try:
        topics = [r[0] or "General" for r in conn.execute(
            "SELECT DISTINCT niche_topic FROM content_reservoir"
            " WHERE COALESCE(is_used, 0) = 0"
            " AND finished_newsletter IS NOT NULL"
            " AND LENGTH(finished_newsletter) > 0").fetchall()]
        if not topics:
            return []
        share = max(1, -(-limit // len(topics)))
        out = []
        for topic in topics:
            rows = conn.execute(
                "SELECT niche_topic, finished_newsletter"
                " FROM content_reservoir"
                " WHERE COALESCE(is_used, 0) = 0"
                " AND finished_newsletter IS NOT NULL"
                " AND LENGTH(finished_newsletter) > 0"
                " AND COALESCE(niche_topic, 'General') = ?"
                " ORDER BY id DESC LIMIT ?", (topic, share)).fetchall()
            out.extend({"niche_topic": t or "General",
                        "finished_newsletter": b} for t, b in rows)
        return out[:limit]
    finally:
        conn.close()


def call(base, path, key, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        base.rstrip("/") + path, data=data, method=
        "POST" if data is not None else "GET",
        headers={"X-Admin-Key": key,
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source-db", default=DEFAULT_SOURCE)
    ap.add_argument("--base-url", default=DEFAULT_BASE)
    ap.add_argument("--limit", type=int, default=2000)
    ap.add_argument("--batch", type=int, default=100)
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()

    stock = read_stock(args.source_db, args.limit)
    topics = {}
    for a in stock:
        topics[a["niche_topic"]] = topics.get(a["niche_topic"], 0) + 1
    print(f"source: {args.source_db}")
    print(f"claimable unused stock read: {len(stock)} rows "
          f"across {len(topics)} topics")
    for t, n in sorted(topics.items(), key=lambda kv: -kv[1])[:12]:
        print(f"  {t}: {n}")

    if not args.execute:
        print("DRY-RUN: nothing sent. Re-run with --execute and "
              "SILVIUS_ADMIN_KEY set to move the stock.")
        return 0

    key = (os.environ.get("SILVIUS_ADMIN_KEY") or "").strip()
    if not key:
        print("BLOCKED: SILVIUS_ADMIN_KEY is not set — the live "
              "book's ADMIN_API_KEY (James's Step-2 paste) is the "
              "only key this path rides. Nothing sent.")
        return 2

    before = call(args.base_url, "/api/system-status", key)
    print(f"live reservoir before: total={before.get('reservoir_total')}"
          f" unused={before.get('reservoir_unused')}")
    inserted = skipped = 0
    for i in range(0, len(stock), args.batch):
        chunk = stock[i:i + args.batch]
        res = call(args.base_url, "/api/admin/reservoir/import", key,
                   {"articles": chunk})
        inserted += int(res.get("inserted", 0))
        skipped += int(res.get("skipped", 0))
        print(f"  batch {i // args.batch + 1}: inserted="
              f"{res.get('inserted')} skipped={res.get('skipped')}"
              f" live_total={res.get('reservoir_total')}")
    after = call(args.base_url, "/api/system-status", key)
    print(f"DONE: inserted={inserted} skipped={skipped}")
    print(f"live reservoir after: total={after.get('reservoir_total')}"
          f" unused={after.get('reservoir_unused')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
