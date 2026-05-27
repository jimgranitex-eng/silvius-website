import os
import py_compile
import sys

root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
errors = []
for dirpath, dirnames, filenames in os.walk(root):
    # skip virtual envs and .git
    if any(skip in dirpath for skip in ('.venv', 'venv', 'env', '.git')):
        continue
    for fn in filenames:
        if fn.endswith('.py'):
            path = os.path.join(dirpath, fn)
            # Skip legacy or intentionally non-importable files that are kept for reference
            if os.path.basename(path) in ('origin_app.py',):
                continue
            try:
                py_compile.compile(path, doraise=True)
            except Exception as e:
                errors.append((path, str(e)))

if not errors:
    print('ALL_PY_COMPILED_OK')
    sys.exit(0)

print('COMPILE_ERRORS')
for p, e in errors:
    print(p)
    print('  ', e)

sys.exit(2)
