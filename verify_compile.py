import py_compile
import sys

try:
    py_compile.compile('app.py', doraise=True)
    print('COMPILE_OK')
except py_compile.PyCompileError as e:
    print('COMPILE_ERROR')
    print(e)
    sys.exit(2)
except Exception as e:
    print('COMPILE_EXCEPTION')
    print(e)
    sys.exit(3)
