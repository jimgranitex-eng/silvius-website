import sys
p = 'c:/Users/ssjin/silvius-mainfix/app.py'
s = open(p, 'r', encoding='utf-8').read()
try:
    compile(s, p, 'exec')
    print('ok')
except SyntaxError as e:
    print('SyntaxError:', e.msg)
    print('line:', e.lineno, 'offset:', e.offset)
    if e.lineno is not None:
        lines = s.splitlines()
        lo = max(0, e.lineno-5)
        hi = min(len(lines), e.lineno+4)
        for idx in range(lo, hi):
            prefix = '>>' if idx+1==e.lineno else '  '
            print(f"{prefix} {idx+1:4}: {lines[idx]}")
    sys.exit(1)
except Exception as e:
    import traceback
    traceback.print_exc()
    sys.exit(2)
