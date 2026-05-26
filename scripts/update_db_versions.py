import sqlite3
import os

DB='empire_customers.db'
print('Using DB:', DB)
conn=sqlite3.connect(DB)
cur=conn.cursor()
# Ensure table
cur.execute('''CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT,
    updated_at TEXT
)''')
# Upsert settings
cur.execute("INSERT OR REPLACE INTO app_settings (key,value,updated_at) VALUES ('active_engine_version', ?, datetime('now'))", ("v7.2.1 [Recovered]",))
cur.execute("INSERT OR REPLACE INTO app_settings (key,value,updated_at) VALUES ('active_newsletter_version', ?, datetime('now'))", ("v7.2.1",))
conn.commit()
print('Updated app_settings:')
for row in cur.execute('SELECT key, value, updated_at FROM app_settings').fetchall():
    print(row)
conn.close()
