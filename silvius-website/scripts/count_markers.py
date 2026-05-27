from pathlib import Path
p = Path(r'C:\Users\ssjin\silvius-website\app.py')
text = p.read_text()
lines = text.splitlines()
print('total lines', len(lines))
for i, l in enumerate(lines):
    s = l.strip()
    if s.startswith('<<<<<<<') or s.startswith('=======') or s.startswith('>>>>>>>'):
        print(i+1, l)
print('done')
