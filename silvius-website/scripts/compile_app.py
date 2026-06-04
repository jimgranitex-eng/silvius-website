import py_compile, sys
try:
    py_compile.compile('app.py', doraise=True)
    print('Compiled OK')
except py_compile.PyCompileError as e:
    print('CompileError:')
    print(e)
except Exception as e:
    print('Error:', e)
