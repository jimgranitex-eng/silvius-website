#!/usr/bin/env python3
"""
refill_tank.py
Standalone script to generate pre-banked evergreen articles and store them
in the `content_reservoir` table. Intended to run locally (not on Render).
"""
import sqlite3
import time
from pathlib import Path

DB_PATH = Path('empire_customers.db')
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
ARTICLES_PER_NICHE = 3

# Import run_ai_task from app.py to leverage existing AI failover logic.
try:
    from app import run_ai_task
except Exception as e:
    print("Warning: could not import run_ai_task from app.py:", e)
    run_ai_task = None

PROMPT_TEMPLATE = (
    "Write a warm, engaging, and highly informative 3-paragraph magazine-style article about a timeless topic "
    "within the niche of {niche}. Format it with HTML tags (<h2>, <p>) and keep it non-political and evergreen."
)


def ensure_tables(conn):
    conn.execute(
        '''CREATE TABLE IF NOT EXISTS content_reservoir (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               niche_topic TEXT,
               raw_source_data TEXT,
               finished_newsletter TEXT,
               is_used INTEGER DEFAULT 0,
               created_at DATETIME DEFAULT CURRENT_TIMESTAMP
           )'''
    )


def bank_article(conn, niche, html_text, raw_source=None):
    conn.execute(
        'INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used) VALUES (?, ?, ?, 0)',
        (niche, raw_source or '', html_text)
    )


def main():
    print('Starting refill_tank...')
    conn = sqlite3.connect(str(DB_PATH))
    try:
        ensure_tables(conn)
        cur = conn.cursor()
        for niche in NICHES:
            for i in range(ARTICLES_PER_NICHE):
                prompt = PROMPT_TEMPLATE.format(niche=niche)
                if run_ai_task:
                    try:
                        print(f"[INFO] Generating article for {niche} ({i+1}/{ARTICLES_PER_NICHE}) using run_ai_task()")
                        html = run_ai_task('CCO', prompt)
                    except Exception as e:
                        print(f"[WARN] run_ai_task failure: {e}. Falling back to simple stub.")
                        html = f"<h2>{niche} Highlights</h2><p>Short evergreen piece generated locally.</p>"
                else:
                    print(f"[INFO] No run_ai_task available; creating stub for {niche} ({i+1}).")
                    html = f"<h2>{niche} Highlights</h2><p>Short evergreen piece generated locally.</p>"

                bank_article(cur, niche, html)
                conn.commit()
                print(f"[SUCCESS] Banked 1 article for {niche}")
                time.sleep(0.5)
        print('[DONE] Refill complete.')
    finally:
        conn.close()


if __name__ == '__main__':
    main()
