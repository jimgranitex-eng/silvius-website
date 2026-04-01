#!/usr/bin/env python3
import sys
import os
os.environ.setdefault('SKIP_INIT_SEED', '1')
# Ensure the project root is on sys.path so we import the local app.py
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from app import seed_reservoir_if_empty, fetch_one


def main():
    topic = 'General Market Radar'
    print('Seeding for topic:', topic)
    try:
        seed_reservoir_if_empty(topic)
    except Exception as e:
        print('Seed failed:', e)
        sys.exit(1)
    row = fetch_one("SELECT id, finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1")
    if not row:
        print('No rows found')
        sys.exit(1)
    print('id=', row[0])
    content = row[1] or ''
    print('--- preview (first 1200 chars) ---')
    print(content[:1200])

if __name__ == '__main__':
    main()
