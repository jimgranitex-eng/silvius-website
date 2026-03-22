import os, json, sys, types
# Prevent redis client from attempting to connect during local smoke tests
sys.modules['redis'] = types.SimpleNamespace(from_url=lambda url: None)
sys.path.insert(0, os.getcwd())
from app import app, engine, text

# Ensure ADMIN_API_KEY is provided in the environment for smoke tests.
key = os.environ.get('ADMIN_API_KEY')
if not key:
    raise RuntimeError('Set ADMIN_API_KEY in environment before running smoke_check.py')

c = app.test_client()
headers = {'X-Admin-Key': key}
paths = [
    '/api/admin/stats',
    '/api/pipeline/stats',
    '/api/marketing/metrics',
    '/api/admin/agents',
    '/api/admin/analytics',
]
for p in paths:
    try:
        r = c.get(p, headers=headers)
        print('---', p, '->', r.status_code)
        try:
            print(json.dumps(r.get_json(), indent=2))
        except Exception:
            print('  (no json)')
    except Exception as e:
        print('ERROR calling', p, e)

with engine.connect() as conn:
    rev = conn.execute(text('SELECT COALESCE(SUM(amount), 0) FROM revenue_ledger')).fetchone()[0] or 0
    lv = conn.execute(text('SELECT COALESCE(SUM(lifetime_value), 0) FROM subscribers')).fetchone()[0] or 0
    print('\nLEDGER_SUM:', float(rev))
    print('LIFETIME_VALUE_SUM:', float(lv))
