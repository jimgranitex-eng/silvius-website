#!/usr/bin/env python3
"""Backfill the asset registry for the deployed lineage (CURATION-FIX §6.6).

Two jobs, both idempotent:
  1. Seed asset_rights from asset_rights_seed.json (the house rights record:
     RIGHTS-MANIFEST-2026-12-08 — 54 distinct Unsplash photos of the deployed
     GLOBAL_IMAGE_MAP pool + the barred publisher class).
  2. Register the deployed SEND HISTORY (subscriber_issues — this tree's
     table carries the sent content inline) as ISSUED assets, so the issue
     gate's memory covers everything already sent before its first live
     decision. Each historical send is registered with its real text scan
     and marked issued with a delivery activity row per record.

Usage:
    python scripts/backfill_asset_registry.py [db_path]
db_path defaults to the tree's configured DB (db.DB_PATH). Safe to re-run:
already-registered reservoir rows are skipped by reservoir_id.
"""
import json
import os
import sqlite3
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import asset_registry as ar  # noqa: E402


def main():
    db_path = sys.argv[1] if len(sys.argv) > 1 else None
    if db_path is None:
        import db as _db
        db_path = _db.DB_PATH
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    ar.ensure_tables(conn)

    # 1) Rights seed
    seed_path = os.path.join(BASE, "asset_rights_seed.json")
    with open(seed_path, encoding="utf-8") as fh:
        seed = json.load(fh)
    n_rights = 0
    for entry in seed.get("rights", []) + seed.get("barred", []):
        ar.record_rights(conn, entry["ref_key"], entry["kind"], entry["licence"],
                         entry["basis"], entry["manifest_ref"], actor="rights-seed")
        n_rights += 1
    print(f"rights seeded: {n_rights}")

    # 2) Send-history backfill. This tree's subscriber_issues shape (app.py's
    # canonical table — the one the scheduler writes) carries the sent content
    # inline: (subscriber_id, issue_number, subject, content, sent_at, status).
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    registered = skipped = deliveries = 0
    if "subscriber_issues" in tables:
        rows = conn.execute(
            "SELECT si.id AS si_id, si.issue_number, si.subject, si.content, "
            "si.sent_at, s.email "
            "FROM subscriber_issues si "
            "LEFT JOIN subscribers s ON s.id = si.subscriber_id "
            "ORDER BY si.id").fetchall()
        seen_text = {}
        for row in rows:
            text = row["content"] or ""
            if not text:
                continue
            tkey = ar.text_scan(text)["key"]
            if tkey in seen_text:
                asset_id = seen_text[tkey]
                skipped += 1
            else:
                existing = conn.execute(
                    "SELECT asset_id FROM asset_registry WHERE text_key = ? ORDER BY created_at ASC LIMIT 1",
                    (tkey,)).fetchone()
                if existing:
                    asset_id = existing[0]
                    skipped += 1
                else:
                    reg = ar.register_asset(
                        conn, kind="issue", reservoir_id=None,
                        issue_no=row["issue_number"],
                        topic=None, title=row["subject"], text_html=text,
                        image_ref=None, source_kind="house-synthesis",
                        source_ref="backfill:subscriber_issues",
                        actor="backfill", near_exact=False,
                        check_image_collision=False)
                    asset_id = reg["asset_id"]
                    # Historical sends are issued by definition.
                    conn.execute(
                        "UPDATE asset_registry SET status='issued', issued_at=? WHERE asset_id=?",
                        (row["sent_at"] or ar._now(), asset_id))
                    conn.commit()
                    registered += 1
                seen_text[tkey] = asset_id
            # Idempotent delivery record: one per subscriber_issues row, ever.
            marker = f"backfill send si_id={row['si_id']}"
            already = conn.execute(
                "SELECT COUNT(*) FROM asset_activity WHERE asset_id=? AND action='delivered' AND detail=?",
                (asset_id, marker)).fetchone()[0]
            if not already:
                ar._activity(conn, asset_id, "delivered", detail=marker,
                             subscriber=row["email"], actor="backfill")
                conn.commit()
                deliveries += 1
    else:
        print("subscriber_issues not present — send-history backfill skipped")

    print(f"send history: {registered} assets registered as issued, "
          f"{skipped} repeat sends of known assets, {deliveries} deliveries recorded")
    print("census:", ar.census(conn))
    conn.close()


if __name__ == "__main__":
    main()
