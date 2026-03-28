from pathlib import Path
p = Path(r'C:\Users\ssjin\silvius-website\app.py')
text = p.read_text()
lines = text.splitlines()
out = []
skip_next_blank = False
for line in lines:
    s = line.strip()
    # remove any conflict marker lines or lines that only contain branch tags
    if '<<<<<<<' in s or '>>>>>>>' in s or s == '=======' or s.startswith('======='):
        continue
    out.append(line)
# write back
p.write_text('\n'.join(out) + '\n')
print('stripped markers')
