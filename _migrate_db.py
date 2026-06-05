
import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "empire_customers.db")

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

# Set PRAGMA user_version
cur.execute("PRAGMA user_version = 1")
print("PRAGMA user_version set to 1")

# Add missing columns to subscribers if they dont exist
cur.execute("PRAGMA table_info(subscribers)")
cols = [c[1] for c in cur.fetchall()]
if "timezone" not in cols:
    cur.execute("ALTER TABLE subscribers ADD COLUMN timezone TEXT")
    print("Added timezone to subscribers")
else:
    print("timezone already exists in subscribers")
if "preferred_delivery_time" not in cols:
    cur.execute("ALTER TABLE subscribers ADD COLUMN preferred_delivery_time TEXT")
    print("Added preferred_delivery_time to subscribers")
else:
    print("preferred_delivery_time already exists in subscribers")

# Add article_id to delivery_logs if missing
cur.execute("PRAGMA table_info(delivery_logs)")
cols = [c[1] for c in cur.fetchall()]
if "article_id" not in cols:
    cur.execute("ALTER TABLE delivery_logs ADD COLUMN article_id INTEGER")
    print("Added article_id to delivery_logs")
else:
    print("article_id already exists in delivery_logs")

# Create schema_migrations table if not exists
cur.execute(
    "CREATE TABLE IF NOT EXISTS schema_migrations ("
    "version INTEGER PRIMARY KEY, "
    "applied_at TEXT DEFAULT CURRENT_TIMESTAMP, "
    "description TEXT)"
)
cur.execute(
    "INSERT OR IGNORE INTO schema_migrations (version, description) VALUES (?, ?)",
    (1, "v7.3.1 alignment - added missing columns, PRAGMA user_version")
)
print("schema_migrations table ensured")

# Update app_settings to new clean version
new_ver = "v7.3.1 | 2026-06-05 | stable"
cur.execute("UPDATE app_settings SET value = ?, updated_at = CURRENT_TIMESTAMP WHERE key = ?", (new_ver, "active_engine_version"))
cur.execute("UPDATE app_settings SET value = ?, updated_at = CURRENT_TIMESTAMP WHERE key = ?", (new_ver, "active_newsletter_version"))
print("app_settings updated to: " + new_ver)

# Update the stale content_reservoir entry with old v7.2.2 engine stamp
cur.execute("SELECT COUNT(*) FROM content_reservoir")
total = cur.fetchone()[0]
if total > 0:
    cur.execute("UPDATE content_reservoir SET finished_newsletter = REPLACE(finished_newsletter, 'v7.2.2 [Editorial V2 Engine]', ?) WHERE finished_newsletter LIKE '%v7.2.2%'", (new_ver,))
    print("Replaced v7.2.2 engine stamp in content_reservoir")
else:
    print("No content_reservoir rows to update")

conn.commit()

# Verify
cur.execute("SELECT key, value FROM app_settings")
print("\nFinal app_settings:")
for r in cur.fetchall():
    print("  " + str(r))

cur.execute("PRAGMA user_version")
print("PRAGMA user_version: " + str(cur.fetchone()[0]))

conn.close()
print("\nDB migration complete!")
