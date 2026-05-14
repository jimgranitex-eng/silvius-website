<<<<<<< HEAD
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
=======
#!/usr/bin/env python3
import os
import importlib
import json

os.environ.setdefault('SKIP_INIT_SEED', '1')
if not os.environ.get('ADMIN_API_KEY'):
    os.environ['ADMIN_API_KEY'] = 'devkey'

mod = importlib.import_module('app')
flask_app = getattr(mod, 'app', None)
if flask_app is None:
    print('ERROR: Flask app object not found as `app` in module')
    raise SystemExit(1)

client = flask_app.test_client()
headers = {'X-Admin-Key': os.environ['ADMIN_API_KEY']}

endpoints = [
    ('GET', '/api/admin/seed-status', None),
    ('POST', '/api/admin/pump-water-tower', {'topic': 'Smoke Test', 'count': 2}),
    ('POST', '/api/admin/run-cloud-scout', {'topic': 'Smoke Test'}),
    ('POST', '/api/admin/resend-welcome', {'email': 'smoke@example.com'}),
    ('POST', '/api/admin/force-fill-reservoir', {'topic': 'Smoke Test'}),
    ('POST', '/__silvius_echo', {'probe': 'smoke-test'}),
]

for method, path, payload in endpoints:
    try:
        if method == 'GET':
            r = client.get(path, headers=headers)
        else:
            r = client.post(path, headers=headers, json=payload)
        try:
            body = r.get_json()
        except Exception:
            body = r.data.decode('utf-8', 'replace')[:400]
        print(f"{method} {path} -> {r.status_code} {json.dumps(body, indent=2) if isinstance(body, (dict, list)) else body}")
    except Exception as e:
        print(f"{method} {path} -> EXCEPTION: {e}")


print('\n--- Now testing cookie-based login (POST /api/admin/login) ---')
try:
    login = client.post('/api/admin/login', json={'key': os.environ['ADMIN_API_KEY']})
    print('LOGIN ->', login.status_code, getattr(login, 'json', login.data.decode('utf-8')[:400]))
except Exception as e:
    print('LOGIN -> EXCEPTION:', e)

for method, path, payload in endpoints:
    try:
        if method == 'GET':
            r = client.get(path)
        else:
            r = client.post(path, json=payload)
        try:
            body = r.get_json()
        except Exception:
            body = r.data.decode('utf-8', 'replace')[:400]
        print(f"COOKIE {method} {path} -> {r.status_code} {json.dumps(body, indent=2) if isinstance(body, (dict, list)) else body}")
    except Exception as e:
        print(f"COOKIE {method} {path} -> EXCEPTION: {e}")
>>>>>>> 45a01650dfafde75b15f7d3723052a8e3563dcde
