import importlib.util
spec = importlib.util.spec_from_file_location('app', r'C:\\Users\\ssjin\\silvius-website\\app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
arts = app.generate_article_batch('General')
print('articles_count:', len(arts))
for i,a in enumerate(arts[:5]):
    print('--- ARTICLE', i, '---')
    print('title:', a.get('title'))
    html = a.get('html') or ''
    print('html_len:', len(html))
    print(html[:800])
