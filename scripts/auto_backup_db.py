import sqlite3
import shutil
import os
from datetime import datetime, timezone

# Automated backup script for empire_customers.db
# Run via cron or scheduled task:
#   Windows: schtasks /create /tn "SilviusDBBackup" /tr "python \path\to\auto_backup_db.py" /sc daily /st 03:00
#   Linux/cron: 0 3 * * * cd /path/to/silvius-website && python scripts/auto_backup_db.py

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(ROOT, "empire_customers.db")
BACKUP_DIR = os.path.join(ROOT, "backups", "db_daily")
MAX_BACKUPS = 14  # Keep 2 weeks of daily backups


def backup_db():
    if not os.path.exists(DB_PATH):
        print("DB not found: " + DB_PATH)
        return False

    os.makedirs(BACKUP_DIR, exist_ok=True)

    # Verify DB integrity before backing up
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("PRAGMA integrity_check")
        result = cur.fetchone()[0]
        cur.execute("PRAGMA user_version")
        schema_ver = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM subscribers")
        subs = cur.fetchone()[0]
        conn.close()
        if result != "ok":
            print("INTEGRITY CHECK FAILED: " + str(result) + " - skipping backup")
            return False
    except Exception as e:
        print("DB check failed: " + str(e) + " - skipping backup")
        return False

    # Create timestamped backup
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_name = "empire_customers_" + ts + ".db"
    backup_path = os.path.join(BACKUP_DIR, backup_name)

    # Use SQLite backup API for consistent snapshot
    try:
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(backup_path)
        src.backup(dst)
        dst.close()
        src.close()
        size_kb = os.path.getsize(backup_path) // 1024
        print("Backup created: " + backup_name + " (" + str(size_kb) + "KB, schema_v" + str(schema_ver) + ", " + str(subs) + " subs)")
    except Exception as e:
        print("Backup failed: " + str(e))
        if os.path.exists(backup_path):
            os.remove(backup_path)
        return False

    # Rotate old backups
    try:
        backups = sorted(
            [f for f in os.listdir(BACKUP_DIR) if f.startswith("empire_customers_") and f.endswith(".db")],
            reverse=True
        )
        for old in backups[MAX_BACKUPS:]:
            os.remove(os.path.join(BACKUP_DIR, old))
            print("Rotated old backup: " + old)
    except Exception as e:
        print("Rotation failed: " + str(e))

    return True


if __name__ == "__main__":
    ok = backup_db()
    if ok:
        print("Auto-backup complete")
    else:
        print("Auto-backup FAILED")
        exit(1)
