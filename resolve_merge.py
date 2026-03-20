from pathlib import Path
p = Path(r'c:\Users\ssjin\silvius-website\app.py')
text = p.read_text()
lines = text.splitlines()
out = []
state = 'normal'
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
# Ensure trailing newline
p.write_text('\n'.join(out) + '\n')
print('merged blocks resolved')
