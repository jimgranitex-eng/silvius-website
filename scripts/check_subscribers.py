import os
import json

os.environ['ADMIN_API_KEY'] = os.environ.get('ADMIN_API_KEY', 'testkey')

from app import init_db, app

init_db()

client = app.test_client()

resp = client.get('/api/admin/subscribers/today', headers={'X-Admin-Key': os.environ['ADMIN_API_KEY']})
print('STATUS', resp.status_code)
print(json.dumps(resp.get_json() or {}, indent=2))