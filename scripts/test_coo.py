import os
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
	sys.path.insert(0, str(REPO_ROOT))

# Do not set ADMIN_API_KEY in scripts. Export it in your environment before running tests.

from app import init_db, app

init_db()

client = app.test_client()

resp = client.post('/api/coo/command', headers={'X-Admin-Key': os.environ['ADMIN_API_KEY'], 'Content-Type': 'application/json'}, json={'command': 'Run a small lead gen test'})
print('STATUS', resp.status_code)
print(json.dumps(resp.get_json() or {}, indent=2))