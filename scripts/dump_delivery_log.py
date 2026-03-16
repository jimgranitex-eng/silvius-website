"""
Dump recent rows from delivery_log for auditing.
Usage:
    python ./scripts/dump_delivery_log.py [--db empire_customers.db] [--limit 100]
"""
import sqlite3
import argparse
import json

parser = argparse.ArgumentParser()
parser.add_argument('--db', default='empire_customers.db')
parser.add_argument('--limit', type=int, default=100)
args = parser.parse_args()

try:
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(
        'SELECT id, email, subject, sent_at, status_code, provider_response, rating FROM delivery_log ORDER BY id DESC LIMIT ?',
        (args.limit,)
    )
    rows = [dict(r) for r in cur.fetchall()]
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    conn.close()
except Exception as e:
    print('Error querying delivery_log:', e)
    raise
