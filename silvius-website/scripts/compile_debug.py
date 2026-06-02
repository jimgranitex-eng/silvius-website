import traceback
p = 'c:/Users/ssjin/silvius-mainfix/app.py'
try:
    with open(p, 'r', encoding='utf-8') as f:
        src = f.read()
    compile(src, p, 'exec')
    print('COMPILE OK')
except Exception:
    traceback.print_exc()
