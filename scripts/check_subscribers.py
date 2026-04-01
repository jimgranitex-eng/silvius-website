import os
import json
import sys
from pathlib import Path

os.environ.setdefault('SKIP_INIT_SEED', '1')

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
	sys.path.insert(0, str(REPO_ROOT))

# Do not set `ADMIN_API_KEY` in committed scripts. Export it in your shell
# before running tests to avoid committing secrets into the repository.

from app import init_db, app

init_db()

client = app.test_client()

resp = client.get('/api/admin/subscribers/today', headers={'X-Admin-Key': os.environ['ADMIN_API_KEY']})
print('STATUS', resp.status_code)
print(json.dumps(resp.get_json() or {}, indent=2))