import py_compile, traceback
import sys
try:
    py_compile.compile('app.py', doraise=True)
    print('OK')
except Exception as e:
    traceback.print_exc()
    with open('tools/compile_err.txt', 'w', encoding='utf-8') as fh:
        traceback.print_exc(file=fh)
    print('COMPILE_FAILED: see tools/compile_err.txt', file=sys.stderr)
