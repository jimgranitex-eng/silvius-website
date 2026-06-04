import os
import shutil
import sqlite3
import sys
from datetime import datetime

DB = os.environ.get('DB_PATH', 'empire_customers.db')
BACKUP_DIR = 'backups'

if not os.path.exists(DB):
    print('Database not found:', DB)
    sys.exit(1)

os.makedirs(BACKUP_DIR, exist_ok=True)
backup_name = f"{os.path.basename(DB)}.{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.bak"
backup_path = os.path.join(BACKUP_DIR, backup_name)
shutil.copy2(DB, backup_path)
print('Backed up DB to', backup_path)

try:
    conn = sqlite3.connect(DB)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='content_reservoir'")
    if not cur.fetchone():
        print('Table content_reservoir not found — no rows changed.')
    else:
        # Mark likely placeholder rows as used to avoid sending them
        cur.execute("UPDATE content_reservoir SET is_used=1 WHERE (finished_newsletter LIKE 'Article %' OR raw_source_data LIKE 'Article %')")
        conn.commit()
        # Count how many rows match that pattern now
        cur.execute("SELECT COUNT(*) FROM content_reservoir WHERE is_used=1 AND (finished_newsletter LIKE 'Article %' OR raw_source_data LIKE 'Article %')")
        count = cur.fetchone()[0]
        print(f'Marked {count} placeholder rows as used.')
    conn.close()
except Exception as e:
    print('Database operation failed:', e)

# Run refill_tank to repopulate
try:
    import refill_tank
    print('Invoking refill_tank.main() to repopulate reservoir...')
    try:
        refill_tank.main()
    except TypeError:
        # Some implementations expect args; try to call without
        refill_tank.main([])
    print('refill_tank completed.')
except Exception as e:
    print('Failed to run refill_tank:', e)
