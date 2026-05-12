import sqlite3
import sys

DB = 'silvius_data.db'
OUT = 'backup_content_reservoir.sql'

try:
    conn = sqlite3.connect(DB)
    with open(OUT, 'w', encoding='utf-8') as f:
        for line in conn.iterdump():
            if 'content_reservoir' in line:
                f.write(f"{line}\n")
    conn.close()
    print(f"Dumped content_reservoir to {OUT}")
except Exception as e:
    print('Backup failed:', e)
    sys.exit(1)
