import os
import sqlite3

db = os.path.join(os.getcwd(), 'silvius_data.db')
print('DB path:', db)
conn = sqlite3.connect(db)
cur = conn.cursor()
cur.execute('SELECT id, niche_topic, finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1')
row = cur.fetchone()
if not row:
    print('No content_reservoir rows found.')
else:
    print('id:', row[0], 'topic:', row[1])
    html = row[2] or ''
    found = 'OPERATOR BONUS' in html or 'CULINARY INTEL' in html or '/// OPERATOR BONUS' in html
    print('Operator bonus present:', found)
    print('pos OPERATOR BONUS:', html.find('OPERATOR BONUS'))
    print('\n--- HTML TAIL PREVIEW (last 800 chars) ---\n')
    print(html[-800:])
