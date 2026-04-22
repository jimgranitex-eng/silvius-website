import os
import sqlite3


def run_scorched_earth():
    print("=== INITIATING SCORCHED EARTH PURGE ===")
    db_path = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or 'silvius_data.db'
    conn = None

    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()

        # 1. Count the pollution
        cur.execute("SELECT COUNT(*) FROM content_reservoir")
        count = cur.fetchone()[0]
        print(f"⚠️ Found {count} contaminated issues in the reservoir.")

        # 2. Obliterate the reservoir
        print("🔥 Incinerating content_reservoir...")
        cur.execute("DELETE FROM content_reservoir")

        # 2b. Remove subscriber memory so tokens no longer point to vaporized articles
        print("🔥 Removing subscriber memory (subscriber_issues, subscribers)...")
        try:
            cur.execute("DELETE FROM subscriber_issues")
            print(f"Deleted {cur.rowcount} rows from subscriber_issues.")
            cur.execute("DELETE FROM subscribers")
            print(f"Deleted {cur.rowcount} rows from subscribers.")
        except sqlite3.OperationalError:
            print("ℹ️ subscriber tables not present; skipping subscriber purge.")

        # 3. Reset the ID counters so we start fresh
        print("🔄 Resetting sequence identity...")
        try:
            cur.execute("DELETE FROM sqlite_sequence WHERE name IN ('content_reservoir', 'delivery_logs', 'subscribers', 'subscriber_issues')")
        except sqlite3.OperationalError:
            print("ℹ️ sqlite_sequence not present; skipping identity reset.")

        conn.commit()

        cur.execute("SELECT COUNT(*) FROM content_reservoir")
        remaining = cur.fetchone()[0]
        print(f"✅ PURGE COMPLETE. Remaining issues in reservoir: {remaining}")
        print("   ACTION REQUIRED: You must now run a Force Fill to generate clean issues.")

    except Exception as e:
        print(f"❌ PURGE FAILED: {e}")
        raise
    finally:
        if conn:
            conn.close()


if __name__ == '__main__':
    run_scorched_earth()
