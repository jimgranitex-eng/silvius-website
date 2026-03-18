#!/usr/bin/env python3
"""Run the morning_prep_bot inner logic locally (bypass admin decorator) and print brief summaries.

Usage: python scripts/run_morning_prep_local.py
"""
from app import morning_prep_bot
import sqlite3
import traceback

def run_and_dump():
    # Call the unwrapped function to perform generation
    try:
        # morning_prep_bot is a Flask view decorated with @require_admin_key;
        # the actual function object is available as __wrapped__
        res = morning_prep_bot.__wrapped__()
        print('Endpoint returned:', res)
    except Exception as e:
        print('Error running morning_prep_bot:', e)
        traceback.print_exc()

    # Dump latest entries
    try:
        conn = sqlite3.connect('empire_customers.db')
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*), SUM(CASE WHEN is_used=0 THEN 1 ELSE 0 END) FROM content_reservoir")
        row = cur.fetchone()
        print('\nTOTAL_ROWS, UNUSED_ROWS ->', row)
        cur.execute("SELECT id, niche_topic, is_used, substr(finished_newsletter,1,800) FROM content_reservoir ORDER BY id DESC LIMIT 12")
        rows = cur.fetchall()
        for r in rows:
            print('\n--- ARTICLE ID:', r[0], 'TOPIC:', r[1], 'IS_USED:', r[2], '---')
            print(r[3])
        conn.close()
    except Exception as e:
        print('ERR inspecting reservoir:', e)


if __name__ == '__main__':
    run_and_dump()
#!/usr/bin/env python3
"""Run the morning_prep_bot inner logic locally (bypass admin decorator) and print brief summaries."""
from app import morning_prep_bot
import sqlite3

def run_and_dump():
    # Call the unwrapped function to perform generation
    try:
        res = morning_prep_bot.__wrapped__()
        print('Endpoint returned:', res)
    except Exception as e:
        print('Error running morning_prep_bot:', e)

    # Dump latest entries
    conn = sqlite3.connect('empire_customers.db')
    cur = conn.cursor()
    cur.execute("SELECT id, niche_topic, substr(finished_newsletter,1,800) FROM content_reservoir ORDER BY id DESC LIMIT 12")
    rows = cur.fetchall()
    for r in rows:
        print('\n--- ARTICLE ID:', r[0], 'TOPIC:', r[1], '---')
        print(r[2])
    conn.close()

if __name__ == '__main__':
    run_and_dump()
