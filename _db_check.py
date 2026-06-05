
import sqlite3
import os

dbs = ['empire_customers.db', 'empire_customers_backup.db', 'silvius_data.db', 'ci_test_audit.db']

for db_name in dbs:
    db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), db_name)
    if not os.path.exists(db_path):
        print(f"
{'='*60}
[SKIP] {db_name} - NOT FOUND
{'='*60}")
        continue
    print(f"
{'='*60}
[DB] {db_name} ({os.path.getsize(db_path)} bytes)
{'='*60}")
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        # Tables
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        tables = [r[0] for r in cur.fetchall()]
        print(f"TABLES ({len(tables)}): {tables}")
        # Schemas
        for t in tables:
            cur.execute(f"PRAGMA table_info({t})")
            cols = cur.fetchall()
            print(f"  {t}: {[c[1] for c in cols]}")
        # App settings
        if 'app_settings' in tables:
            cur.execute("SELECT * FROM app_settings")
            rows = cur.fetchall()
            print(f"
APP_SETTINGS ({len(rows)} rows):")
            for r in rows:
                print(f"  {r}")
        # Subscriber count
        if 'subscribers' in tables:
            cur.execute("SELECT COUNT(*) FROM subscribers")
            print(f"  subscribers count: {cur.fetchone()[0]}")
        # Content reservoir count
        if 'content_reservoir' in tables:
            cur.execute("SELECT COUNT(*) FROM content_reservoir")
            total = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM content_reservoir WHERE is_used=0")
            unused = cur.fetchone()[0]
            print(f"  content_reservoir: {total} total, {unused} unused")
        # Legal reviews count
        if 'legal_reviews' in tables:
            cur.execute("SELECT COUNT(*) FROM legal_reviews")
            print(f"  legal_reviews count: {cur.fetchone()[0]}")
        # Delivery logs count
        if 'delivery_logs' in tables:
            cur.execute("SELECT COUNT(*) FROM delivery_logs")
            print(f"  delivery_logs count: {cur.fetchone()[0]}")
        # SQLite version
        cur.execute("SELECT sqlite_version()")
        print(f"  SQLite version: {cur.fetchone()[0]}")
        # User version pragma
        cur.execute("PRAGMA user_version")
        print(f"  PRAGMA user_version: {cur.fetchone()[0]}")
        conn.close()
    except Exception as e:
        print(f"  ERROR: {e}")
