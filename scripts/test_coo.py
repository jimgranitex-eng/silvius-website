import os
import json
import sys
from pathlib import Path

os.environ.setdefault('SKIP_INIT_SEED', '1')

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
	sys.path.insert(0, str(REPO_ROOT))

# Do not set ADMIN_API_KEY in scripts. Export it in your environment before running tests.

from app import init_db, app

init_db()

client = app.test_client()

admin_key = os.environ.get('ADMIN_API_KEY')
if not admin_key:
	raise RuntimeError('ADMIN_API_KEY must be set in the environment before running test_coo.py')
resp = client.post('/api/coo/command', headers={'X-Admin-Key': admin_key, 'Content-Type': 'application/json'}, json={'command': 'Run a small lead gen test'})
print('STATUS', resp.status_code)
print(json.dumps(resp.get_json() or {}, indent=2))