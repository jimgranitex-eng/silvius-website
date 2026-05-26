import importlib.util
spec = importlib.util.spec_from_file_location('app', r'C:\\Users\\ssjin\\silvius-website\\app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
rows = app.query_sql('SELECT id, niche_topic, finished_newsletter, raw_newsletter, raw_source_data, created_at FROM content_reservoir ORDER BY id DESC LIMIT 5')
for r in rows:
    print('ID:', r.get('id'))
    print('topic:', r.get('niche_topic'))
    fn = r.get('finished_newsletter') or ''
    rn = r.get('raw_newsletter') or ''
    rs = r.get('raw_source_data') or ''
    print('finished_newsletter_len:', len(fn))
    print('raw_newsletter_len:', len(rn))
    print('raw_source_data_len:', len(rs))
    print('created_at:', r.get('created_at'))
    print('---')
