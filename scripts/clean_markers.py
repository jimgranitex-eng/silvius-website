from pathlib import Path
p=Path('app.py')
text=p.read_text(encoding='utf-8')
lines=text.splitlines()
new=[l for l in lines if not (l.strip().startswith('<<<<<<<') or l.strip().startswith('=======') or l.strip().startswith('>>>>>>>'))]
# write backup
bak=p.with_suffix('.py.bak')
bak.write_text('\n'.join(lines), encoding='utf-8')
p.write_text('\n'.join(new), encoding='utf-8')
print('Cleaned markers; backup at', bak)
