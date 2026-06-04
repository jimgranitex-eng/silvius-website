
import py_compile
import sys

files = ['dashboard_helpers.py', 'dashboard_routes.py', 'app.py']
ok = True
for f in files:
    try:
        py_compile.compile(f, doraise=True)
        print(f'OK: {f}')
    except py_compile.PyCompileError as e:
        print(f'FAIL: {f} - {e}')
        ok = False

if ok:
    print('ALL FILES COMPILE OK')
else:
    print('SOME FILES FAILED')
    sys.exit(1)
