import os
import sys

# import the app module
try:
    import app as silvius_app
except Exception as e:
    print('IMPORT_ERROR', e)
    sys.exit(2)

print('APP_ROOT_PATH:', silvius_app.app.root_path)
print('TEMPLATE_FOLDER:', silvius_app.app.template_folder)
print('CWD:', os.getcwd())

# Check that files exist relative to repo root
candidates = ['index.html', 'admin.html', 'Admin007X$.html', os.path.join(silvius_app.app.template_folder, 'signup.html')]
for f in candidates:
    print('EXISTS:', f, os.path.exists(f))

# Ensure DB tables
try:
    silvius_app.ensure_basic_tables()
    print('ENSURE_TABLES_OK')
except Exception as e:
    print('ENSURE_TABLES_ERROR', e)

# Use Flask test client to request endpoints
client = silvius_app.app.test_client()
for path in ['/', '/signup', '/admin?key=empire_master_key_2026', '/command-center?key=empire_master_key_2026']:
    try:
        res = client.get(path)
        print('PATH', path, 'STATUS', res.status_code, 'LENGTH', len(res.get_data(as_text=False) or b''))
    except Exception as e:
        print('REQUEST_ERROR', path, e)

# Check direct access to static paths
for p in ['/index.html', '/admin.html', '/Admin007X$.html']:
    try:
        res = client.get(p)
        print('STATIC', p, 'STATUS', res.status_code)
    except Exception as e:
        print('STATIC_ERROR', p, e)
