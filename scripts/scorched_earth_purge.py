<<<<<<< HEAD
import os
import sys
import sqlite3

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))


def run_scorched_earth():
    print("=== INITIATING SCORCHED EARTH PURGE ===")
    db_path = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or 'silvius_data.db'
    conn = None

    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()

        cur.execute("SELECT COUNT(*) FROM content_reservoir")
        count = cur.fetchone()[0]
        print(f"⚠️ Found {count} contaminated issues in the reservoir.")

        print("🔥 Incinerating content_reservoir...")
        cur.execute("DELETE FROM content_reservoir")

        print("🔄 Resetting sequence identity...")
        cur.execute("DELETE FROM sqlite_sequence WHERE name='content_reservoir'")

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
=======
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

        # 3. Reset the ID counter so we start fresh at Issue #1
        print("🔄 Resetting sequence identity...")
        try:
            cur.execute("DELETE FROM sqlite_sequence WHERE name='content_reservoir'")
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

>>>>>>> 45a01650dfafde75b15f7d3723052a8e3563dcde
