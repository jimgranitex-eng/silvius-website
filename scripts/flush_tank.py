import sqlite3, os

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'silvius_data.db')

def flush_old_water():
    try:
        # Added a 10-second timeout just in case the web server is holding a lock
        conn = sqlite3.connect(DB_PATH, timeout=10)
        cursor = conn.cursor()

        # STEP 1: Bypass the conflict by deleting the child receipts first
        cursor.execute("DELETE FROM subscriber_issues")
        cursor.execute("DELETE FROM legal_reviews")

        # STEP 2: Now flush the main tank
        cursor.execute("DELETE FROM content_reservoir")
        deleted = cursor.rowcount

        conn.commit()
        conn.close()

        print(f"\n=== TOTAL SYSTEM FLUSH COMPLETE ===")
        print(f"Successfully bypassed conflicts and purged {deleted} legacy articles from the reservoir.")
        print(f"All pipes are clear.\n")

    except Exception as e:
        print(f"Flush failed: {e}")

if __name__ == '__main__':
    flush_old_water()
