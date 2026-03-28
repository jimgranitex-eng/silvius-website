from pathlib import Path
p = Path('app.py')
s = p.read_text().splitlines()
for i,l in enumerate(s, start=1):
    t = l.strip()
    if t.startswith('<<<<<<<') or t.startswith('=======') or t.startswith('>>>>>>>'):
        print(i, repr(l))
