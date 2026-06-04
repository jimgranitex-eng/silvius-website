import importlib.util
import os
import traceback

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
os.chdir(ROOT)

try:
    app_path = os.path.join(ROOT, 'app.py')
    spec = importlib.util.spec_from_file_location('silvius_app', app_path)
    app_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app_module)
except Exception:
    print('IMPORT_FAIL')
    print(traceback.format_exc())
    raise

print('MODULE_FILE', getattr(app_module, '__file__', 'unknown'))
print('HAS_APP', hasattr(app_module, 'app'))
if not hasattr(app_module, 'app'):
    names = [n for n in dir(app_module) if n.lower() in ('app', 'application')]
    print('APP_LIKE_NAMES', names)
    raise AttributeError("module 'app' has no attribute 'app'")

app = app_module.app

paths = [
    '/',
    '/admin',
    '/admin.html',
    '/index.html',
    '/assets/js/ai-core.js',
    '/api/health',
]

with app.test_client() as client:
    for p in paths:
        try:
            resp = client.get(p)
            print(f'STATUS {p} {resp.status_code}')
        except Exception:
            print(f'{p} -> EXCEPTION')
            print(traceback.format_exc())
