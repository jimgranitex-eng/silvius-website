from pathlib import Path
import sys

root = Path('.')
files = list(root.rglob('*.py'))
changed = []
for p in files:
    text = p.read_text()
    if '<<<<<<<' in text or '>>>>>>>' in text or '=======' in text:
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
            if state in ('skip','keep') and s.startswith('>>>>>>>'):
                state = 'normal'
                continue
            if state == 'normal' or state == 'keep':
                out.append(line)
        # backup
        p.with_suffix(p.suffix + '.bak').write_text(text)
        p.write_text('\n'.join(out) + '\n')
        changed.append(str(p))

print('resolved in', len(changed), 'files')
for c in changed:
    print(' -', c)
