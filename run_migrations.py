import sqlite3

conn = sqlite3.connect(r'C:\x\silvius-website\silvius_data.db')
c = conn.cursor()

columns_to_add = [
    ('agent_audit', 'task', 'TEXT'),
    ('subscribers', 'ab_version', 'TEXT DEFAULT "v1"'),
    ('content_reservoir', 'raw_newsletter', 'TEXT'),
    ('agent_shifts', 'performance_score', 'REAL DEFAULT 0'),
    ('agent_audit', 'task', 'TEXT'),
]

for table, column, col_type in columns_to_add:
    try:
        c.execute(f'ALTER TABLE {table} ADD COLUMN {column} {col_type}')
        print(f'Added {column} to {table}')
    except Exception as e:
        print(f'{column} on {table}: {e}')

conn.commit()
conn.close()
print('Done')