# pre_deploy_test.py — Run with: python pre_deploy_test.py
import os
import sys
import traceback
"""
pre_deploy_test.py — Run with: python pre_deploy_test.py
Updated to use the app's sqlite helpers instead of SQLAlchemy engine.
"""

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)
os.environ.setdefault('SKIP_INIT_SEED', '1')

if not os.environ.get('ADMIN_API_KEY'):
    print("❌ ADMIN_API_KEY is not set. Export a test-only admin key before running pre_deploy_test.py")
    sys.exit(1)

print("=== SILVIUS EMPIRE PRE-DEPLOY SAFETY CHECK ===")

try:
    import py_compile
    py_compile.compile("app.py", doraise=True)
    print("✅ Syntax check: PASS")
except Exception as e:
    print("❌ Syntax Error:", e)
    sys.exit(1)

try:
    import app
    print("✅ Full import test: PASS (app loaded cleanly)")
except Exception as e:
    print("❌ Import failed (this would crash Render):")
    print(traceback.format_exc())
    sys.exit(1)
print('\n--- Now running admin smoke tests via Flask test client ---')
try:
    import importlib
    mod = importlib.import_module('app')
    # Debug: list registered routes to diagnose missing endpoints
    try:
        print('\n[debug] Registered Flask routes:')
        for r in sorted(mod.app.url_map.iter_rules(), key=lambda x: x.rule):
            print('  ', r.rule, sorted(list(r.methods)))
    except Exception as e:
        print('[debug] Failed to list routes:', e)
    flask_app = getattr(mod, 'app', None)
    if flask_app is None:
        print('ERROR: Flask app object not found as `app` in module')
        sys.exit(1)

    client = flask_app.test_client()
    headers = {'X-Admin-Key': os.environ['ADMIN_API_KEY']}

    print('Calling /api/admin/seed-status (GET)')
    r = client.get('/api/admin/seed-status', headers=headers)
    print(' ->', r.status_code, getattr(r, 'json', r.data.decode('utf-8')[:400]))

    print('Calling /api/admin/pump-water-tower (POST)')
    r = client.post('/api/admin/pump-water-tower', headers=headers, json={'topic': 'Smoke Test', 'count': 2})
    print(' ->', r.status_code, getattr(r, 'json', r.data.decode('utf-8')[:400]))

    print('Calling /api/admin/run-cloud-scout (POST)')
    r = client.post('/api/admin/run-cloud-scout', headers=headers, json={'topic': 'Smoke Test'})
    print(' ->', r.status_code, getattr(r, 'json', r.data.decode('utf-8')[:400]))

    print('Calling /api/admin/resend-welcome (POST)')
    r = client.post('/api/admin/resend-welcome', headers=headers, json={'email': 'smoke@example.com'})
    print(' ->', r.status_code, getattr(r, 'json', r.data.decode('utf-8')[:400]))

    # Use the app's helper functions for DB checks (no SQLAlchemy required)
    try:
        db_scalar = getattr(mod, 'scalar', lambda q, p=(): 0)
        cr = db_scalar('SELECT COUNT(*) FROM content_reservoir') or 0
        dl = db_scalar('SELECT COUNT(*) FROM delivery_logs') or 0
        print('DB content_reservoir count =', cr)
        print('DB delivery_logs count =', dl)
    except Exception as e:
        print('DB checks failed:', e)

    print('\n✅ Admin smoke tests completed (inspect outputs above for failures)')
except Exception:
    print('Admin smoke tests failed:')
    print(traceback.format_exc())
    sys.exit(1)