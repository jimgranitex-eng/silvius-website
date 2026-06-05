
import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "empire_customers_backup.db")

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

# Set PRAGMA user_version
cur.execute("PRAGMA user_version = 1")

# Update app_settings to new clean version
new_ver = "v7.3.1 | 2026-06-05 | stable"
cur.execute("UPDATE app_settings SET value = ?, updated_at = CURRENT_TIMESTAMP WHERE key = ?", (new_ver, "active_engine_version"))
cur.execute("UPDATE app_settings SET value = ?, updated_at = CURRENT_TIMESTAMP WHERE key = ?", (new_ver, "active_newsletter_version"))

# Replace old version stamps in content_reservoir
cur.execute("SELECT COUNT(*) FROM content_reservoir")
total = cur.fetchone()[0]
if total > 0:
    cur.execute("UPDATE content_reservoir SET finished_newsletter = REPLACE(finished_newsletter, ?, ?) WHERE finished_newsletter LIKE ?", ("v7.2.2 [Editorial V2 Engine]", new_ver, "%v7.2.2%"))
    print("Replaced v7.2.2 in content_reservoir of backup DB")

# Create schema_migrations table
cur.execute(
    "CREATE TABLE IF NOT EXISTS schema_migrations ("
    "version INTEGER PRIMARY KEY, "
    "applied_at TEXT DEFAULT CURRENT_TIMESTAMP, "
    "description TEXT)"
)
cur.execute(
    "INSERT OR IGNORE INTO schema_migrations (version, description) VALUES (?, ?)",
    (1, "v7.3.1 alignment")
)

conn.commit()

# Verify
cur.execute("SELECT key, value FROM app_settings")
print("Backup DB app_settings:")
for r in cur.fetchall():
    print("  " + str(r))
cur.execute("PRAGMA user_version")
print("PRAGMA user_version: " + str(cur.fetchone()[0]))

conn.close()
print("Backup DB migration complete!")
