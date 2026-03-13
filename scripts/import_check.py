import py_compile
import importlib
import traceback

LOG = []

try:
    py_compile.compile('app.py', doraise=True)
    LOG.append('py_compile: OK')
except Exception as e:
    LOG.append('py_compile ERROR:')
    LOG.append(traceback.format_exc())

try:
    importlib.invalidate_caches()
    import app
    LOG.append('import app: OK')
except Exception:
    LOG.append('import app ERROR:')
    LOG.append(traceback.format_exc())

print('\n'.join(LOG))
