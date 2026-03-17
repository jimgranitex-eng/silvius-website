#!/usr/bin/env python3
"""Populate content_reservoir with evergreen fallback content.

This script is intentionally offline-friendly and does not require AI APIs.
"""

import html
import os
import random
import sqlite3
import sys
import time
import traceback
from datetime import datetime, UTC

DB_PATH = os.path.join(os.path.dirname(__file__), "empire_customers.db")
ARTICLES_PER_NICHE = 3

NICHES = [
    "Everyday AI & Simple Tech",
    "Home Gardening & Botany",
    "Culinary Arts & Easy Recipes",
    "World Travel & Hidden Gems",
    "Fascinating History & Antiquities",
    "Classic Sports & Golf",
    "Pets & Wildlife Wonders",
    "Smart Retirement & Savings",
    "DIY Hobbies & Woodworking",
    "Classic Cinema & Television",
    "Family Heritage & Genealogy",
    "Home Improvement & Organization",
    "Boating, Fishing & The Outdoors",
    "Vintage Cars & Motoring",
]


def ensure_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            raw_source_data TEXT,
            finished_newsletter TEXT,
            is_used INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )


def local_generator(niche):
    title = f"{niche} - Practical Briefing"
    # This local generator intentionally produces a strict structure:
    # one <h2> followed by exactly three <p> elements to match the
    # delivery wrapper's expectations (Straitjacket-compliant).
    openers = [
        "Start with one change you can apply this week.",
        "A simple routine beats a complicated plan every time.",
        "Small, repeatable actions produce the best long-term outcomes.",
    ]
    p1 = f"{random.choice(openers)} This briefing focuses on {niche.lower()} with clear, no-fluff guidance."
    p2 = "Pick one measurable goal, execute for seven days, and keep notes on what actually moves results."
    p3 = f"Share wins with your community and refine what works. In {niche.lower()}, consistency compounds into durable skill."
    return "\n".join([
        f"<h2>{html.escape(title)}</h2>",
        f"<p>{html.escape(p1)}</p>",
        f"<p>{html.escape(p2)}</p>",
        f"<p>{html.escape(p3)}</p>",
    ])


def main():
    print(f"Refill Tank start. DB path: {DB_PATH}")
    conn = None
    total = 0
    try:
        conn = sqlite3.connect(DB_PATH)
        ensure_table(conn)
        cur = conn.cursor()

        for niche in NICHES:
            for idx in range(ARTICLES_PER_NICHE):
                body = local_generator(niche)
                raw = f"generated_on={datetime.now(UTC).isoformat()};source=refill_tank"
                cur.execute(
                    "INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at) VALUES (?, ?, ?, 0, CURRENT_TIMESTAMP)",
                    (niche, raw, body),
                )
                conn.commit()
                # Diagnostic: print a preview of the generated HTML to help debug pipeline
                try:
                    preview = body.replace('\n', ' ')[:400]
                    print(f"GENERATED_BRIEF_PREVIEW for {niche}: {preview}")
                except Exception:
                    pass
                total += 1
                print(f"[SUCCESS] Banked article {idx + 1}/{ARTICLES_PER_NICHE} for {niche}")
                time.sleep(0.15)

        print(f"Refill complete. Total articles banked: {total}")
        return 0
    except Exception as err:
        print(f"Fatal error during refill: {err}")
        traceback.print_exc()
        if conn:
            conn.rollback()
        return 1
    finally:
        if conn:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())
