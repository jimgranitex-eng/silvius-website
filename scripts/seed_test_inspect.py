import importlib.util
spec = importlib.util.spec_from_file_location('app', r'C:\\Users\\ssjin\\silvius-website\\app.py')
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
print('Deleting existing reservoir rows...')
app.execute_sql('DELETE FROM content_reservoir', commit=True)
print('Seeding...')
seeded = app.seed_reservoir_if_empty('General')
print('seeded:', seeded)
cols = app.query_sql("PRAGMA table_info(content_reservoir)")
print('table columns:')
print(cols)
row = app.fetch_one('SELECT * FROM content_reservoir ORDER BY id DESC LIMIT 1', ())
if row:
    print('row keys:', list(row.keys()))
    html = row.get('html') or row.get('content') or ''
    print('html_len:', len(html))
    print('\n--- HTML SAMPLE START ---\n')
    print(html[:1200])
    print('\n--- HTML SAMPLE END ---\n')
else:
    print('no row')
