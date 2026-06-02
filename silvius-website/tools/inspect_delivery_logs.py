import sqlite3
import pprint
DB = r'C:\workspace\silvius-website\empire_customers.db'
conn = sqlite3.connect(DB)
cur = conn.cursor()
try:
    cur.execute("PRAGMA table_info(delivery_logs)")
    cols = cur.fetchall()
    print('COLUMNS:', cols)
    cur.execute("SELECT * FROM delivery_logs ORDER BY id DESC LIMIT 5")
    rows = cur.fetchall()
    pprint.pprint(rows)
    print('\n--- content_reservoir (latest rows) ---')
    try:
        cur.execute("SELECT id, niche_topic, is_used, substr(finished_newsletter,1,120), created_at FROM content_reservoir ORDER BY id DESC LIMIT 5")
        cr = cur.fetchall()
        pprint.pprint(cr)
    except Exception as e:
        print('content_reservoir query failed:', e)
    print('\n--- delivery_log (legacy) ---')
    try:
        cur.execute("PRAGMA table_info(delivery_log)")
        dl_cols = cur.fetchall()
        print('delivery_log cols:', dl_cols)
        cur.execute("SELECT * FROM delivery_log ORDER BY id DESC LIMIT 5")
        dl_rows = cur.fetchall()
        pprint.pprint(dl_rows)
    except Exception as e:
        print('delivery_log query failed:', e)
except Exception as e:
    print('ERROR', e)
finally:
    cur.close()
    conn.close()
