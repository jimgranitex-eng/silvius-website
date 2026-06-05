"""Update app_settings and content_reservoir versions across local SQLite DB files.

This script will:
- find local .db and .db.bak files under the repository
- create a timestamped backup for each DB it will modify (backups/db_version_updates/)
- ensure `app_settings` exists and set `active_newsletter_version` and `active_engine_version`
- replace occurrences of the old version text inside `content_reservoir.finished_newsletter`

Use carefully. Prefer running in a dev/staging environment first. This script only updates local files.
"""

import os
import sqlite3
import shutil
import glob
from datetime import datetime
import argparse


def find_db_files(root='.'):
    patterns = ['**/*.db', '**/*.db.bak']
    found = []
    for p in patterns:
        found.extend(glob.glob(os.path.join(root, p), recursive=True))
    # normalize and dedupe
    found = sorted(set([os.path.normpath(p) for p in found]))
    # prefer primary names in repo root when duplicates exist
    return found


def backup_db(path, out_dir='backups/db_version_updates'):
    os.makedirs(out_dir, exist_ok=True)
    ts = datetime.utcnow().strftime('%Y%m%d_%H%M%S')
    dest = os.path.join(out_dir, os.path.basename(path) + '.' + ts + '.bak')
    shutil.copy2(path, dest)
    return dest


def update_db(path, newsletter_version, engine_version, old_version_replace=None):
    print(f"\nProcessing DB: {path}")
    try:
        bak = backup_db(path)
        print(' Backed up to:', bak)
    except Exception as e:
        print(' Backup failed:', e)
        return False

    try:
        conn = sqlite3.connect(path, timeout=20)
        cur = conn.cursor()

        # ensure app_settings exists
        cur.execute('''CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )''')

        # upsert keys
        cur.execute("INSERT OR REPLACE INTO app_settings (key,value,updated_at) VALUES ('active_engine_version', ?, datetime('now'))", (engine_version,))
        cur.execute("INSERT OR REPLACE INTO app_settings (key,value,updated_at) VALUES ('active_newsletter_version', ?, datetime('now'))", (newsletter_version,))

        # optionally replace old version occurrences in content_reservoir
        if old_version_replace:
            # only run if content_reservoir exists
            cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='content_reservoir'")
            if cur.fetchone():
                cur.execute("UPDATE content_reservoir SET finished_newsletter = replace(finished_newsletter, ?, ?) WHERE finished_newsletter LIKE '%' || ? || '%'", (old_version_replace, newsletter_version, old_version_replace))
                print(' Replaced occurrences of', old_version_replace, 'in content_reservoir (if any)')

        conn.commit()

        # print current values for verification
        cur.execute("SELECT key, value FROM app_settings WHERE key IN ('active_newsletter_version','active_engine_version')")
        rows = cur.fetchall()
        for r in rows:
            print(' ', r[0], '->', r[1])

        cur.close()
        conn.close()
        return True
    except Exception as e:
        print(' Update failed:', e)
        try:
            conn.close()
        except Exception:
            pass
        return False


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--newsletter-version', default='v7.3.1 | 2026-06-05 | stable', help='Target newsletter version')
    p.add_argument('--engine-version', default='v7.3.1 | 2026-06-05 | stable', help='Target engine version')
    p.add_argument('--old-version', default='v7.2.2', help='Old version text to replace inside content')
    p.add_argument('--root', default='.', help='Repository root to scan for DB files')
    args = p.parse_args()

    dbs = find_db_files(args.root)
    if not dbs:
        print('No .db files found under', os.path.abspath(args.root))
        return

    print('Found DB files:')
    for d in dbs:
        print(' -', d)

    for d in dbs:
        update_db(d, args.newsletter_version, args.engine_version, args.old_version)


if __name__ == '__main__':
    main()
