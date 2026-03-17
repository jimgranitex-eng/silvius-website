#!/usr/bin/env python3
import sqlite3, sys
DB='empire_customers.db'
try:
    conn=sqlite3.connect(DB)
    cur=conn.cursor()
    cur.execute("SELECT COUNT(*), SUM(CASE WHEN is_used=0 THEN 1 ELSE 0 END) FROM content_reservoir")
    row=cur.fetchone()
    print('TOTAL_ROWS, UNUSED_ROWS ->', row)
    cur.execute("SELECT id, niche_topic, is_used, substr(finished_newsletter,1,200) FROM content_reservoir ORDER BY id DESC LIMIT 10")
    for r in cur.fetchall():
        print('\nID:', r[0], 'TOPIC:', r[1], 'IS_USED:', r[2])
        print(r[3])
    conn.close()
except Exception as e:
    print('ERR', e)
    sys.exit(1)
