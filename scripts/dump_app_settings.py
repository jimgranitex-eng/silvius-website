import sqlite3, os
DB=os.path.join(os.path.dirname(__file__), '..', 'empire_customers.db')
print('DB path:', DB)
print('Exists:', os.path.exists(DB))
if not os.path.exists(DB):
    print('No local DB found')
    raise SystemExit(0)
conn=sqlite3.connect(DB)
cur=conn.cursor()
try:
    cur.execute('SELECT key, value FROM app_settings')
    rows=cur.fetchall()
    print('app_settings rows:')
    for k,v in rows:
        print(k, '=>', v)
except Exception as e:
    print('query failed:', e)
finally:
    conn.close()
