import sqlite3
import os

root = os.path.dirname(os.path.abspath(__file__))

for dbname in ["empire_customers.db", "empire_customers_backup.db"]:
    db = os.path.join(root, dbname)
    if not os.path.exists(db):
        print("SKIP " + dbname)
        continue
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    try:
        cur.execute("ALTER TABLE subscribers ADD COLUMN ab_version TEXT DEFAULT 'v1'")
        conn.commit()
        print(dbname + ": added ab_version column")
    except Exception as e:
        print(dbname + ": " + str(e))
    conn.close()

print("Done!")
