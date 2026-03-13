import json

from app import init_db, app

init_db()
client = app.test_client()
resp = client.get('/api/system-status')
print('STATUS', resp.status_code)
print(json.dumps(resp.get_json() or {}, indent=2))