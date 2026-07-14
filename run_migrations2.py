import sqlite3

conn = sqlite3.connect(r'C:\x\silvius-website\silvius_data.db')
c = conn.cursor()

columns_to_add = [
    ('content_reservoir', 'sanitized_at', 'TEXT'),
    ('agent_audit', 'source', 'TEXT'),
    ('agent_audit', 'reason', 'TEXT'),
    ('agent_audit', 'input_tokens', 'INTEGER DEFAULT 0'),
    ('agent_audit', 'output_tokens', 'INTEGER DEFAULT 0'),
    ('agent_audit', 'task', 'TEXT'),
    ('content_reservoir', 'raw_newsletter', 'TEXT'),
    ('agent_shifts', 'performance_score', 'REAL DEFAULT 0'),
    ('agent_audit', 'agent', 'TEXT'),
    ('delivery_logs', 'source', 'TEXT'),
    ('subscribers', 'ab_version', 'TEXT DEFAULT "v1"'),
]

for table, column, col_type in columns_to_add:
    try:
        c.execute(f'ALTER TABLE agent_audit ADD COLUMN task TEXT')
    except Exception as e:
        pass
    try:
        c.execute(f'ALTER TABLE subscribers ADD COLUMN ab_version TEXT DEFAULT "v1"')
    except Exception as e:
        pass
    try:
        c.execute(f'ALTER TABLE content_reservoir ADD COLUMN sanitized_at TEXT')
        print(f'Added sanitized_at to content_reservoir')
    except Exception as e:
        print(f'sanitized_at: {e}')
    try:
        c.execute(f'ALTER TABLE agent_audit ADD COLUMN source TEXT')
        print(f'Added source to agent_audit')
    except Exception as e:
        print(f'source: {e}')
    try:
        c.execute(f'ALTER TABLE agent_audit ADD COLUMN reason TEXT')
        print(f'Added reason to agent_audit')
    except Exception as e:
        print(f'reason: {e}')
    try:
        c.execute(f'ALTER TABLE agent_audit ADD COLUMN input_tokens INTEGER DEFAULT 0')
        print(f'Added input_tokens to agent_audit')
    except Exception as e:
        print(f'input_tokens: {e}')
    try:
        c.execute(f'ALTER TABLE agent_audit ADD COLUMN output_tokens INTEGER DEFAULT 0')
        print(f'Added output_tokens to agent_audit')
    except Exception as e:
        print(f'output_tokens: {e}')
    try:
        c.execute(f'ALTER TABLE agent_audit ADD COLUMN agent TEXT')
        print(f'Added agent to agent_audit')
    except Exception as e:
        print(f'agent: {e}')
    try:
        c.execute(f'ALTER TABLE delivery_logs ADD COLUMN source TEXT')
        print(f'Added source to delivery_logs')
    except Exception as e:
        print(f'delivery_logs source: {e}')

conn.commit()
conn.close()
print('Done')