#!/usr/bin/env python3
"""Purge the content_reservoir and run seed_reservoir_if_empty to refill.
This script is intended for local deterministic seeding after code changes.
"""
from app import execute_sql, seed_reservoir_if_empty, scalar, ensure_basic_tables

print('Ensuring tables...')
ensure_basic_tables()

print('Purging content_reservoir...')
try:
    execute_sql('DELETE FROM content_reservoir', (), commit=True)
    # Reset sqlite_sequence if present
    try:
        execute_sql("DELETE FROM sqlite_sequence WHERE name='content_reservoir'", (), commit=True)
    except Exception:
        pass
    print('Purge complete.')
except Exception as e:
    print('Purge failed:', e)

print('Seeding reservoir...')
try:
    seed_reservoir_if_empty('General Intelligence')
    count = scalar('SELECT COUNT(*) FROM content_reservoir') or 0
    print('Seed complete. Items in reservoir:', count)
except Exception as e:
    print('Seed failed:', e)
