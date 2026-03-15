#!/usr/bin/env python3
"""refill_tank.py

Standalone script to bulk-generate evergreen content and populate the
`content_reservoir` table in `empire_customers.db`.

Behavior:
- Connects to local SQLite `empire_customers.db` in repo root.
- Ensures `content_reservoir` table exists.
- Iterates 14 niches and generates 3 articles per niche (42 total).
- Tries to call `run_ai_task` from `app.py` if importable; otherwise uses
  a conservative local generator to produce HTML-formatted copy.
- Prints progress to stdout for operator visibility.

This script is designed to run locally (do NOT push to Render).
"""
import sqlite3
import os
import time
import random
import html
import sys
import traceback
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), 'empire_customers.db')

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
    conn.execute('''
        CREATE TABLE IF NOT EXISTS content_reservoir (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            niche_topic TEXT,
            raw_source_data TEXT,
            finished_newsletter TEXT,
            is_used INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')


def try_import_run_ai_task():
    """Attempt to import run_ai_task from app.py.

    Disabled by default to avoid side-effects on import. To enable,
    set environment variable `USE_APP_AI=1` before running this script.
    Returns callable or None.
    """
    if os.environ.get('USE_APP_AI', '0') != '1':
        print('Skipping import of app.py (set USE_APP_AI=1 to enable)')
        return None
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location('app', os.path.join(os.path.dirname(__file__), 'app.py'))
        app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app)
        if hasattr(app, 'run_ai_task'):
            return getattr(app, 'run_ai_task')
    except Exception as e:
        print('Importing app.py failed:', e)
        traceback.print_exc()
    return None


def local_generator(niche):
    """Conservative local HTML generator when no AI provider is available."""
    title = f"{niche} — A Practical Guide"
    paragraphs = []
    starters = [
        "In this short guide, we focus on practical tips and easy wins.",
        "Seasoned readers will appreciate concise, actionable advice.",
        "These ideas are designed to be accessible and repeatable.",
    ]
    bodies = [
        f"{random.choice(starters)} Here are three clear steps you can try today to get better results in {niche.lower()}.",
        f"We recommend starting small: choose one manageable task and iterate. Habit and consistency beat complexity every time.",
        f"Finally, keep it simple and share what works with your community — small experiments compound into meaningful outcomes for enthusiasts of {niche.lower()}.",
    ]
    paragraphs = [f"<p>{html.escape(p)}</p>" for p in bodies]
    h2 = f"<h2>{html.escape(title)}</h2>"
    return '\n'.join([h2] + paragraphs)


def generate_article(niche, run_ai_callable=None):
    prompt = (
        f"Write a warm, engaging, and highly informative 3-paragraph magazine-style article "
        f"about a timeless topic within the niche of {niche}. Format it with HTML tags (<h2>, <p>). No news, no politics."
    )
    # Prefer the imported run_ai_task if available
    if callable(run_ai_callable):
        try:
            text = run_ai_callable('CCO', prompt)
            if isinstance(text, bytes):
                text = text.decode('utf-8', errors='replace')
            if text and text.strip():
                return str(text).strip()
        except Exception:
            pass
    # Fallback local generator
    return local_generator(niche)


def main():
    print(f"Refill Tank — DB: {DB_PATH}")
    if not os.path.exists(DB_PATH):
        print("Database not found; a new SQLite database will be created at the path above.")

    run_ai = try_import_run_ai_task()
    if run_ai:
        print("Using run_ai_task from app.py for generation (enabled).")
    else:
        print("Using local generator fallback (no external AI will be called).")

    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        ensure_table(conn)
        cur = conn.cursor()
        total = 0
        for niche in NICHES:
            for i in range(3):
                try:
                    article_html = generate_article(niche, run_ai_callable=run_ai)
                    raw = f"generated_on={datetime.utcnow().isoformat()};source=refill_tank"
                    cur.execute(
                        'INSERT INTO content_reservoir (niche_topic, raw_source_data, finished_newsletter, is_used, created_at) VALUES (?,?,?,?,CURRENT_TIMESTAMP)',
                        (niche, raw, article_html, 0)
                    )
                    conn.commit()
                    total += 1
                    print(f"[SUCCESS] Banked 1 article for {niche} ({i+1}/3)")
                except Exception as e:
                    print(f"[ERROR] Failed to insert article for {niche}: {e}")
                    traceback.print_exc()
                    if conn:
                        conn.rollback()
                # Be polite to APIs / CPU — tiny sleep
                time.sleep(0.6)

        print(f"Refill complete. Total articles banked: {total}")
    except Exception as outer_e:
        print('Fatal error during refill: ', outer_e)
        traceback.print_exc()
        sys.exit(1)
    finally:
        if conn:
            conn.close()


if __name__ == '__main__':
    main()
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
