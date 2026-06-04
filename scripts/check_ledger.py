"""
Simple helper to inspect revenue_ledger and subscribers lifetime_value without requiring sqlite3 CLI.
Run: python .\\scripts\\check_ledger.py
"""
import os
import sqlite3
from sqlalchemy import create_engine, text

# Use same DATABASE_URL resolution as app if present
DATABASE_URL = os.environ.get('DATABASE_URL', None)
if not DATABASE_URL:
    # default to local sqlite db in repo
    DATABASE_URL = 'sqlite:///empire_customers.db'

# Support simple sqlite fallback to allow quick local checks without DB client
if DATABASE_URL.startswith('sqlite:///'):
    db_path = DATABASE_URL.replace('sqlite:///', '')
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.cursor()
        cur.execute('SELECT COALESCE(SUM(amount),0) FROM revenue_ledger')
        ledger_sum = cur.fetchone()[0]
        cur.execute('SELECT COALESCE(SUM(lifetime_value),0) FROM subscribers')
        lifetime_sum = cur.fetchone()[0]
        print('DB file:', db_path)
        print('revenue_ledger sum:', float(ledger_sum))
        print('subscribers lifetime_value sum:', float(lifetime_sum))
        conn.close()
    except Exception as e:
        print('Error reading sqlite DB:', e)
else:
    # For non-sqlite DBs, use SQLAlchemy to run same queries
    try:
        from sqlalchemy import create_engine
        engine = create_engine(DATABASE_URL)
        with engine.connect() as conn:
            r = conn.execute(text('SELECT COALESCE(SUM(amount),0) FROM revenue_ledger')).fetchone()
            s = conn.execute(text('SELECT COALESCE(SUM(lifetime_value),0) FROM subscribers')).fetchone()
            print('revenue_ledger sum:', float(r[0] or 0))
            print('subscribers lifetime_value sum:', float(s[0] or 0))
    except Exception as e:
        print('Error connecting to DB:', e)
