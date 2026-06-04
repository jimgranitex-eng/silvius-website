import os
import sqlite3

db = os.environ.get('SILVIUS_DB_PATH') or 'c:/Users/ssjin/silvius-mainfix/silvius_data.db'
conn = sqlite3.connect(db)
conn.row_factory = sqlite3.Row
cur = conn.cursor()
cur.execute('SELECT id, niche_topic, is_used, created_at FROM content_reservoir ORDER BY id ASC')
rows = cur.fetchall()
print('Total items:', len(rows))
for r in rows:
    print(r['id'], r['niche_topic'], r['is_used'], r['created_at'])
conn.close()
