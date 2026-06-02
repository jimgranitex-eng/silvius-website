import traceback

fn = 'origin_app.py'
print('COMPILING', fn)
try:
    s = open(fn, 'r', encoding='utf-8').read()
    compile(s, fn, 'exec')
    print('COMPILE_OK')
except Exception:
    traceback.print_exc()
