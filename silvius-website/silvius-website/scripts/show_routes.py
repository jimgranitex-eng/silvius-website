<<<<<<< HEAD
#!/usr/bin/env python3
import os
import importlib
import sys

# Safe default for local debugging
os.environ.setdefault('SKIP_INIT_SEED', '1')
if not os.environ.get('ADMIN_API_KEY'):
    os.environ['ADMIN_API_KEY'] = 'devkey'

# Ensure the repo root is first on sys.path so importing `app` resolves the local module
try:
    repo_root = os.path.dirname(os.path.dirname(__file__))
except Exception:
    repo_root = os.getcwd()
if repo_root and repo_root not in sys.path:
    sys.path.insert(0, repo_root)

mod = None
try:
    # Try normal import first
    mod = importlib.import_module('app')
    mf = getattr(mod, '__file__', '') or ''
    if not (mf and os.path.abspath(mf).startswith(os.path.abspath(repo_root))):
        # Imported `app` is not the local one; force-load local file
        raise Exception('imported non-local app')
except Exception:
    try:
        from importlib.util import spec_from_file_location, module_from_spec
        app_path = os.path.join(repo_root, 'app.py')
        spec = spec_from_file_location('local_app', app_path)
        mod = module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception:
        raise

flask_app = getattr(mod, 'app', None)
if flask_app is None:
    print('ERROR: Flask app object not found as `app` in module')
    raise SystemExit(1)

print('Registered Flask routes:')
for rule in sorted(flask_app.url_map.iter_rules(), key=lambda r: (r.rule, sorted(list(r.methods or [])))):
    methods = ','.join(sorted(list(rule.methods or [])))
    print(f"{methods:20} {rule.rule}")
=======
#!/usr/bin/env python3
import os
import importlib
import sys

# Safe default for local debugging
os.environ.setdefault('SKIP_INIT_SEED', '1')
if not os.environ.get('ADMIN_API_KEY'):
    os.environ['ADMIN_API_KEY'] = 'devkey'

# Ensure the repo root is first on sys.path so importing `app` resolves the local module
try:
    repo_root = os.path.dirname(os.path.dirname(__file__))
except Exception:
    repo_root = os.getcwd()
if repo_root and repo_root not in sys.path:
    sys.path.insert(0, repo_root)

mod = None
try:
    # Try normal import first
    mod = importlib.import_module('app')
    mf = getattr(mod, '__file__', '') or ''
    if not (mf and os.path.abspath(mf).startswith(os.path.abspath(repo_root))):
        # Imported `app` is not the local one; force-load local file
        raise Exception('imported non-local app')
except Exception:
    try:
        from importlib.util import spec_from_file_location, module_from_spec
        app_path = os.path.join(repo_root, 'app.py')
        spec = spec_from_file_location('local_app', app_path)
        mod = module_from_spec(spec)
        spec.loader.exec_module(mod)
    except Exception:
        raise

flask_app = getattr(mod, 'app', None)
if flask_app is None:
    print('ERROR: Flask app object not found as `app` in module')
    raise SystemExit(1)

print('Registered Flask routes:')
for rule in sorted(flask_app.url_map.iter_rules(), key=lambda r: (r.rule, sorted(list(r.methods or [])))):
    methods = ','.join(sorted(list(rule.methods or [])))
    print(f"{methods:20} {rule.rule}")
>>>>>>> 45a01650dfafde75b15f7d3723052a8e3563dcde
