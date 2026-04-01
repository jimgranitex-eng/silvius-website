import os
import json
import sys
from pathlib import Path

os.environ.setdefault('SKIP_INIT_SEED', '1')

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import app, scalar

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
    '/api/admin/seed-status',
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

print('\nSUBSCRIBERS:', int(scalar('SELECT COUNT(*) FROM subscribers') or 0))
print('DELIVERY_LOGS:', int(scalar('SELECT COUNT(*) FROM delivery_logs') or 0))
print('UNUSED_ARTICLES:', int(scalar('SELECT COUNT(*) FROM content_reservoir WHERE is_used = 0') or 0))
