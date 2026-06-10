#!/usr/bin/env python3
import os
import sqlite3
import datetime
import sys

# Determine repository root (one level up from scripts folder)
repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# DB path resolution mirrors app.py
db_path = os.environ.get('SILVIUS_DB_PATH') or os.environ.get('DB_PATH') or os.path.join(repo_root, 'empire_customers.db')

v = "v7.3.3 | 2026-06-05 | stable"
ts = datetime.datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')

try:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute('CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT, updated_at TEXT)')
    cur.execute("INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)", ("active_engine_version", v, ts))
    cur.execute("INSERT OR REPLACE INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)", ("active_newsletter_version", v, ts))
    conn.commit()
    conn.close()
    print("DB_UPDATED", db_path)
except Exception as e:
    print("DB_UPDATE_FAILED", str(e))
    sys.exit(1)
