#!/usr/bin/env python3
import sqlite3, os
DB = os.path.join(os.getcwd(), 'empire_customers.db')
if not os.path.exists(DB):
    print('DB_NOT_FOUND:', DB)
    raise SystemExit(1)
conn = sqlite3.connect(DB)
conn.row_factory = sqlite3.Row
cur = conn.cursor()
try:
    cur.execute('SELECT id, finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1')
    row = cur.fetchone()
    if not row:
        print('NO_ROW')
    else:
        print('ID:', row['id'])
        html_blob = row['finished_newsletter'] or ''
        snippet = html_blob[:4000]
        print(snippet)
        with open('scripts/latest_issue_preview.html','w',encoding='utf-8') as f:
            f.write(html_blob)
        print('\nWrote scripts/latest_issue_preview.html')
except Exception as e:
    print('query failed', e)
finally:
    try:
        cur.close()
    except:
        pass
    try:
        conn.close()
    except:
        pass
