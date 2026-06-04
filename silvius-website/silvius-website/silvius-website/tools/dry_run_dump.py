#!/usr/bin/env python3
import sqlite3
import os
import sys

HERE = os.path.dirname(__file__)
DB = os.path.join(HERE, '..', 'empire_customers.db')
COUNT = int(sys.argv[1]) if len(sys.argv) > 1 else 3

if not os.path.exists(DB):
    print('Database not found at', DB)
    sys.exit(1)

conn = sqlite3.connect(DB)
cur = conn.cursor()

# Ensure delivery_log exists and has article_id
cur.execute("""
CREATE TABLE IF NOT EXISTS delivery_log (
    id INTEGER PRIMARY KEY,
    email TEXT,
    provider_response TEXT,
    status TEXT,
    article_id INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
)
""")
conn.commit()

# Ensure article_id column exists (safe on older schemas)
cols = [r[1] for r in cur.execute("PRAGMA table_info(delivery_log)").fetchall()]
if 'article_id' not in cols:
    try:
        cur.execute("ALTER TABLE delivery_log ADD COLUMN article_id INTEGER")
        conn.commit()
    except Exception as e:
        print('Could not add article_id column:', e)

# Select preferred non-seeded newest
cur.execute("SELECT id FROM content_reservoir WHERE coalesce(is_used,0)=0 AND (raw_source_data NOT LIKE 'seeded:%' OR raw_source_data IS NULL) ORDER BY created_at DESC LIMIT ?", (COUNT,))
rows = [r[0] for r in cur.fetchall()]

if len(rows) < COUNT:
    need = COUNT - len(rows)
    # select additional from any unused excluding already chosen
    placeholders = ','.join('?' for _ in rows) if rows else None
    if rows:
        q = f"SELECT id FROM content_reservoir WHERE coalesce(is_used,0)=0 AND id NOT IN ({placeholders}) ORDER BY created_at DESC LIMIT ?"
        params = tuple(rows) + (need,)
    else:
        q = "SELECT id FROM content_reservoir WHERE coalesce(is_used,0)=0 ORDER BY created_at DESC LIMIT ?"
        params = (need,)
    cur.execute(q, params)
    more = [r[0] for r in cur.fetchall()]
    rows.extend(more)

if not rows:
    print('No unused articles found in reservoir.')
    conn.close()
    sys.exit(0)

print('Selected article ids:', rows)

# Mark selected as used in one transaction and insert dry-run logs
try:
    cur.execute('BEGIN')
    placeholders = ','.join('?' for _ in rows)
    cur.execute(f"UPDATE content_reservoir SET is_used=1 WHERE id IN ({placeholders})", tuple(rows))
    for aid in rows:
        cur.execute("INSERT INTO delivery_log (email, provider_response, status, article_id) VALUES (?, ?, ?, ?)",
                    ('dry-run@example.com', 'dry-run', 'queued', aid))
    conn.commit()
    print('Marked as used and wrote delivery_log entries for', len(rows), 'articles')
except Exception as e:
    conn.rollback()
    print('Transaction failed:', e)
finally:
    conn.close()

print('Dry run complete.')
