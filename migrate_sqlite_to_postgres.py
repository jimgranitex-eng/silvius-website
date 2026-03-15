"""
Lightweight migration script: copy key tables from SQLite (default) to Postgres target.

Usage (example):
  export DATABASE_URL='sqlite:///empire_customers.db'
  export TARGET_DATABASE_URL='postgresql://user:pass@localhost/empire'
  python migrate_sqlite_to_postgres.py

This script is intentionally simple and does not alter or drop tables.
Test in staging before running against production.
"""
import os
from sqlalchemy import create_engine, text

SRC = os.environ.get('DATABASE_URL', 'sqlite:///empire_customers.db')
DST = os.environ.get('TARGET_DATABASE_URL')
if not DST:
    print('TARGET_DATABASE_URL not set. Set to your Postgres DB and re-run.')
    raise SystemExit(1)

src_engine = create_engine(SRC, future=True)
dst_engine = create_engine(DST, future=True)

TABLES = ['subscribers', 'internal_comms', 'settings', 'agent_audit']

with src_engine.connect() as s, dst_engine.begin() as d:
    for t in TABLES:
        print(f'Migrating table: {t}')
        try:
            rows = s.execute(text(f'SELECT * FROM {t}')).fetchall()
            if not rows:
                print(f'  no rows in {t}, skipping')
                continue
            cols = rows[0].keys()
            placeholders = ','.join([f':{c}' for c in cols])
            insert_sql = text(f'INSERT INTO {t} ({",".join(cols)}) VALUES ({placeholders})')
            count = 0
            for r in rows:
                data = {c: r[c] for c in cols}
                try:
                    d.execute(insert_sql, data)
                    count += 1
                except Exception as e:
                    print(f'  failed to insert row into {t}: {e}')
            print(f'  inserted {count} rows into {t}')
        except Exception as e:
            print(f'  error reading {t} from source: {e}')

print('Migration completed. Verify data and indexes in target DB.')