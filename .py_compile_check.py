import py_compile, traceback
try:
    py_compile.compile('app.py', doraise=True)
    print('PY_COMPILE_OK')
except Exception:
    traceback.print_exc()
    print('PY_COMPILE_FAILED')
