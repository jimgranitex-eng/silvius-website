with open(r'C:\x\silvius-website\app.py', 'r', encoding='utf-8') as f:
    c = f.read()
idx = c.find('def generate_article_batch(')
next_def = c.find('\ndef ', idx+20)
print(c[idx:next_def][-3000:])