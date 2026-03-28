import os
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
	sys.path.insert(0, str(REPO_ROOT))

# Do NOT set secrets in committed scripts. Set ADMIN_API_KEY in the environment
# before running tests. For local convenience, you can export a test key in your
# shell: `export ADMIN_API_KEY=testkey` (Unix) or set-Item env:ADMIN_API_KEY testkey (PowerShell)

from app import init_db, app

init_db()

client = app.test_client()

# Use environment ADMIN_API_KEY if set, otherwise fall back to default test key
admin_key = os.environ.get('ADMIN_API_KEY', 'empire_master_key_2026')
resp = client.post('/api/admin/resend-welcome', headers={'X-Admin-Key': admin_key, 'Content-Type': 'application/json'}, json={'email': 'example@example.com'})
print('STATUS', resp.status_code)
print(json.dumps(resp.get_json() or {}, indent=2))