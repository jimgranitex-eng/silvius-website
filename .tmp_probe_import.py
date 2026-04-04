import importlib,traceback,sys
try:
    m = importlib.import_module('app')
    print('MODULE_FILE', getattr(m,'__file__',None))
    print('HAS_APP', hasattr(m,'app'))
    print('DIR_SAMPLE', dir(m)[:200])
except Exception:
    traceback.print_exc()
    sys.exit(1)
