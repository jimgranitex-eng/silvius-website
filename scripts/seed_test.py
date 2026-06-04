import importlib
m = importlib.import_module('app')
print('Deleting existing reservoir rows...')
m.execute_sql('DELETE FROM content_reservoir', commit=True)
print('Seeding...')
seeded = m.seed_reservoir_if_empty('General')
print('seeded:', seeded)
row = m.fetch_one('SELECT id, topic, title, html FROM content_reservoir ORDER BY id DESC LIMIT 1', ())
if row:
    print('id:', row.get('id'), 'topic:', row.get('topic'))
    html = row.get('html') or ''
    print('html_len:', len(html))
    print('\n--- HTML SAMPLE START ---\n')
    print(html[:1200])
    print('\n--- HTML SAMPLE END ---\n')
else:
    print('no row')
