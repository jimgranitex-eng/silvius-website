import os
import importlib
import json

import sys

os.environ.setdefault('ADMIN_API_KEY', 'devkey')

# Ensure the repo root is first on sys.path so importing `app` resolves the local module
try:
    repo_root = os.path.dirname(os.path.dirname(__file__))
except Exception:
    repo_root = os.getcwd()
if repo_root and repo_root not in sys.path:
    sys.path.insert(0, repo_root)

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
