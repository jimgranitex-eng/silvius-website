#!/usr/bin/env python3
import sys
import os
os.environ.setdefault('SKIP_INIT_SEED', '1')
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from app import execute_sql, seed_reservoir_if_empty


def main(topic='General Market Radar'):
    print('Purging content_reservoir ...')
    try:
        execute_sql('DELETE FROM content_reservoir', commit=True)
        print('Purge complete.')
    except Exception as e:
        print('Purge failed:', e)
        return

    print('Seeding new batch for topic:', topic)
    try:
        seed_reservoir_if_empty(topic)
        rows = execute_sql('SELECT id, created_at FROM content_reservoir ORDER BY id DESC LIMIT 5') or []
        print('New articles:', [r[0] for r in rows])
    except Exception as e:
        print('Seeding failed:', e)

if __name__ == '__main__':
    main()
