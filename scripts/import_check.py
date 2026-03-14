import py_compile
import importlib
import traceback
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

LOG = []

try:
    py_compile.compile(str(REPO_ROOT / 'app.py'), doraise=True)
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
