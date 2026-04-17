"""
Dump recent rows from the current delivery log table for auditing.
Usage:
    python ./scripts/dump_delivery_log.py [--db silvius_data.db] [--limit 100]
"""
import sqlite3
import argparse
import json

parser = argparse.ArgumentParser()
parser.add_argument('--db', default='silvius_data.db')
parser.add_argument('--limit', type=int, default=100)
args = parser.parse_args()

try:
    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    table_names = {row['name'] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    if 'delivery_logs' in table_names:
        cur.execute(
            'SELECT id, target_email, subject, status, provider_response, created_at FROM delivery_logs ORDER BY id DESC LIMIT ?',
            (args.limit,),
        )
    elif 'delivery_log' in table_names:
        cur.execute(
            'SELECT id, email AS target_email, subject, status_code AS status, provider_response, sent_at AS created_at FROM delivery_log ORDER BY id DESC LIMIT ?',
            (args.limit,),
        )
    else:
        raise RuntimeError('No delivery log table found (checked delivery_logs and delivery_log).')

    rows = [dict(r) for r in cur.fetchall()]
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    conn.close()
except Exception as e:
    print('Error querying delivery logs:', e)
    raise
