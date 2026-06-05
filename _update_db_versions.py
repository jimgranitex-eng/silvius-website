"""
One-time script: Update empire_customers.db settings table
to v7.3.3 for active_engine_version and active_newsletter_version.
"""
import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "empire_customers.db")
NEW_VERSION = "v7.3.3 | 2026-06-05 | stable"

print(f"DB path: {DB_PATH}")
print(f"Exists: {os.path.exists(DB_PATH)}")

conn = sqlite3.connect(DB_PATH)
c = conn.cursor()

# Show current state
c.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in c.fetchall()]
print(f"Tables: {tables}")

# Check settings table
c.execute("SELECT * FROM settings")
rows = c.fetchall()
print(f"Settings rows ({len(rows)}):")
for row in rows:
    print(f"  {row}")

# Update active_engine_version
try:
    c.execute("UPDATE settings SET value=? WHERE key='active_engine_version'", (NEW_VERSION,))
    print(f"Updated active_engine_version: {c.rowcount} row(s)")
except Exception as e:
    print(f"Error updating engine version: {e}")

# Update active_newsletter_version
try:
    c.execute("UPDATE settings SET value=? WHERE key='active_newsletter_version'", (NEW_VERSION,))
    print(f"Updated active_newsletter_version: {c.rowcount} row(s)")
except Exception as e:
    print(f"Error updating newsletter version: {e}")

conn.commit()

# Verify
c.execute("SELECT * FROM settings")
rows = c.fetchall()
print(f"\nAfter update - Settings rows:")
for row in rows:
    print(f"  {row}")

conn.close()
print("\nDone! Database versions updated to v7.3.3")
