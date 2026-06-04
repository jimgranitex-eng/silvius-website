import py_compile, traceback
p = 'c:/Users/ssjin/silvius-mainfix/app.py'
try:
    py_compile.compile(p, doraise=True)
    print('COMPILE OK')
except Exception:
    traceback.print_exc()
