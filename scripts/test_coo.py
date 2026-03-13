import os, json

os.environ['ADMIN_API_KEY'] = 'testkey'

from app import init_db, app

init_db()

client = app.test_client()

resp = client.post('/api/office/issue-order', headers={'X-Admin-Key': 'testkey', 'Content-Type': 'application/json'}, json={'command': 'Run a small lead gen test'})
print('STATUS', resp.status_code)
print(json.dumps(resp.get_json() or {}, indent=2))
