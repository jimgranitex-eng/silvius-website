import io,sys
p=r'C:\workspace\silvius-website\app.py'
with io.open(p,'r',encoding='utf-8') as f:
    lines=f.readlines()
for i,l in enumerate(lines, start=1):
    if '<h2>EXECUTIVE SUMMARY</h2>' in l or 'text_to_process.replace' in l or 'text_to_process =' in l:
        print(i, l.rstrip())
# print a bit of context around sanitizer function def
for i,l in enumerate(lines, start=1):
    if l.strip().startswith('def sanitize_article_html('):
        start=i
        end=min(len(lines), i+80)
        print('\n-- sanitize_article_html context lines %d..%d --' % (start,end))
        for j in range(start, end+1):
            print(j, lines[j-1].rstrip())
        break
