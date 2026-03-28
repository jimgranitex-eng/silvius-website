from pathlib import Path
from shutil import copyfile

# Conservative resolver: keeps the content between '=======' and '>>>>>>>' (the incoming/keep side)
p = Path(r'c:\Users\ssjin\silvius-website\app.py')
bak = p.with_suffix('.py.bak')
copyfile(p, bak)
text = p.read_text()
lines = text.splitlines()
out = []
state = 'normal'  # normal | skip | keep
for line in lines:
    s = line.strip()
    if s.startswith('<<<<<<<'):
        state = 'skip'
        continue
    if state == 'skip' and s.startswith('======='):
        state = 'keep'
        continue
    if state in ('skip', 'keep') and s.startswith('>>>>>>>'):
        state = 'normal'
        continue
    if state == 'normal' or state == 'keep':
        out.append(line)

# Write resolved file
p.write_text('\n'.join(out) + '\n')
print('merged blocks resolved; backup written to', bak)
