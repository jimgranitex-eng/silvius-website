#!/usr/bin/env python3
import os
import importlib

# Safe default for local debugging
os.environ.setdefault('SKIP_INIT_SEED', '1')
if not os.environ.get('ADMIN_API_KEY'):
    os.environ['ADMIN_API_KEY'] = 'devkey'

mod = importlib.import_module('app')
flask_app = getattr(mod, 'app', None)
if flask_app is None:
    print('ERROR: Flask app object not found as `app` in module')
    raise SystemExit(1)

print('Registered Flask routes:')
for rule in sorted(flask_app.url_map.iter_rules(), key=lambda r: (r.rule, sorted(list(r.methods or [])))):
    methods = ','.join(sorted(list(rule.methods or [])))
    print(f"{methods:20} {rule.rule}")
