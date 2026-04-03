import os
import importlib
import json

os.environ.setdefault('ADMIN_API_KEY', 'devkey')

mod = importlib.import_module('app')
flask_app = getattr(mod, 'app', None)
if flask_app is None:
    print('ERROR: app not found')
    raise SystemExit(1)

print('[debug] Registered routes:')
for r in sorted(flask_app.url_map.iter_rules(), key=lambda x: x.rule):
    print('  ', r.rule, sorted(list(r.methods)))

client = flask_app.test_client()
headers = {'X-Admin-Key': os.environ['ADMIN_API_KEY'], 'Content-Type': 'application/json'}

endpoints = [
    ('/api/admin/seed-status', 'GET', None),
    ('/api/admin/pump-water-tower', 'POST', json.dumps({'topic': 'Smoke Test', 'count': 2})),
    ('/api/admin/run-cloud-scout', 'POST', json.dumps({'topic': 'Smoke Test'})),
    ('/api/admin/resend-welcome', 'POST', json.dumps({'email': 'smoke@example.com'})),
    ('/api/cron/trigger', 'POST', json.dumps({'topic': 'Smoke Test'})),
    ('/api/admin/force-fill-reservoir', 'POST', json.dumps({'topic': 'Smoke Test'})),
]

for path, method, data in endpoints:
    try:
        if method == 'GET':
            r = client.get(path, headers=headers)
        else:
            r = client.post(path, headers=headers, data=data)
        body = None
        try:
            body = r.get_json()
        except Exception:
            body = r.data.decode('utf-8')[:400]
        print(f'[{r.status_code}] {method} {path} ->', body)
    except Exception as e:
        print('ERROR calling', path, e)
