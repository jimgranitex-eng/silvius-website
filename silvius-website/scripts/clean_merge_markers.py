import re
from pathlib import Path
p = Path('app.py')
src = p.read_text()
lines = src.splitlines()
cleaned = []
for ln in lines:
    if ln.strip().startswith('<<<<<<<') or ln.strip().startswith('=======') or ln.strip().startswith('>>>>>>>'):
        continue
    cleaned.append(ln)
new = '\n'.join(cleaned) + '\n'
# backup
p.with_suffix('.py.bak').write_text(src)
p.write_text(new)
print('cleaned markers, backup saved to', p.with_suffix('.py.bak'))
