import sys
p='app.py'
with open(p,'r',encoding='utf-8') as f:
    for i,l in enumerate(f,1):
        if '\t' in l[:8]:
            print('TAB at',i,repr(l[:80]))
        # detect unindent irregularities: lines that start with fewer spaces but previous non-blank line had more
    print('done')
