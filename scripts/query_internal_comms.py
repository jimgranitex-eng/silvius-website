"""
Query the local SQLite DB for recent internal_comms rows.
Usage:
    python ./scripts/query_internal_comms.py [--db empire_customers.db] [--limit 20]
"""
import sqlite3
import argparse

p = argparse.ArgumentParser()
p.add_argument('--db', default='empire_customers.db')
p.add_argument('--limit', type=int, default=20)
args = p.parse_args()

try:
    conn = sqlite3.connect(args.db)
    cur = conn.cursor()
    cur.execute('SELECT id, timestamp, sender, message FROM internal_comms ORDER BY id DESC LIMIT ?', (args.limit,))
    rows = cur.fetchall()
    for r in rows:
        print(r)
    conn.close()
except Exception as e:
    print('Error querying DB:', e)
    raise
