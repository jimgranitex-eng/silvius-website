import importlib.util
spec = importlib.util.spec_from_file_location('app', r'C:\\Users\\ssjin\\silvius-website\\app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
print('Deleting existing reservoir rows...')
app.execute_sql('DELETE FROM content_reservoir', commit=True)
print('Seeding...')
seeded = app.seed_reservoir_if_empty('General')
print('seeded:', seeded)
row = app.fetch_one('SELECT id, topic, title, html FROM content_reservoir ORDER BY id DESC LIMIT 1', ())
if row:
    print('id:', row.get('id'), 'topic:', row.get('topic'))
    html = row.get('html') or ''
    print('html_len:', len(html))
    print('\n--- HTML SAMPLE START ---\n')
    print(html[:1200])
    print('\n--- HTML SAMPLE END ---\n')
else:
    print('no row')
