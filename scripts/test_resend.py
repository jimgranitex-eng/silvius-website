import os
import json
import sys
from pathlib import Path

os.environ.setdefault('SKIP_INIT_SEED', '1')

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
	sys.path.insert(0, str(REPO_ROOT))

# Do NOT set secrets in committed scripts. Set ADMIN_API_KEY in the environment
# before running tests. Example:
# shell: `export ADMIN_API_KEY=your-test-admin-key` (Unix)
# or PowerShell: `$env:ADMIN_API_KEY = 'your-test-admin-key'`

from app import init_db, app

init_db()

client = app.test_client()

# Use environment ADMIN_API_KEY if set, otherwise fall back to default test key
admin_key = os.environ.get('ADMIN_API_KEY', '')
if not admin_key:
	print('ERROR: ADMIN_API_KEY not set in environment. Export it before running tests.')
	import sys; sys.exit(1)
resp = client.post('/api/admin/resend-welcome', headers={'X-Admin-Key': admin_key, 'Content-Type': 'application/json'}, json={'email': 'example@example.com'})
print('STATUS', resp.status_code)
print(json.dumps(resp.get_json() or {}, indent=2))