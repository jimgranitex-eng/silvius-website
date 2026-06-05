
import sqlite3
import os

dbs = ["empire_customers.db", "empire_customers_backup.db", "silvius_data.db", "ci_test_audit.db"]

for db_name in dbs:
    db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), db_name)
    if not os.path.exists(db_path):
        print("[SKIP] " + db_name + " - NOT FOUND")
        continue
    size = os.path.getsize(db_path)
    print("=" * 60)
    print("[DB] " + db_name + " (" + str(size) + " bytes)")
    print("=" * 60)
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
        tables = [r[0] for r in cur.fetchall()]
        print("TABLES (" + str(len(tables)) + "): " + str(tables))
        for t in tables:
            cur.execute("PRAGMA table_info(" + t + ")")
            cols = cur.fetchall()
            col_names = [c[1] for c in cols]
            print("  " + t + ": " + str(col_names))
        if "app_settings" in tables:
            cur.execute("SELECT * FROM app_settings")
            rows = cur.fetchall()
            print("APP_SETTINGS (" + str(len(rows)) + " rows):")
            for r in rows:
                print("  " + str(r))
        if "subscribers" in tables:
            cur.execute("SELECT COUNT(*) FROM subscribers")
            print("  subscribers count: " + str(cur.fetchone()[0]))
        if "content_reservoir" in tables:
            cur.execute("SELECT COUNT(*) FROM content_reservoir")
            total = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM content_reservoir WHERE is_used=0")
            unused = cur.fetchone()[0]
            print("  content_reservoir: " + str(total) + " total, " + str(unused) + " unused")
        if "legal_reviews" in tables:
            cur.execute("SELECT COUNT(*) FROM legal_reviews")
            print("  legal_reviews count: " + str(cur.fetchone()[0]))
        if "delivery_logs" in tables:
            cur.execute("SELECT COUNT(*) FROM delivery_logs")
            print("  delivery_logs count: " + str(cur.fetchone()[0]))
        cur.execute("SELECT sqlite_version()")
        print("  SQLite version: " + str(cur.fetchone()[0]))
        cur.execute("PRAGMA user_version")
        print("  PRAGMA user_version: " + str(cur.fetchone()[0]))
        conn.close()
    except Exception as e:
        print("  ERROR: " + str(e))
