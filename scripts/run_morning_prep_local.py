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
