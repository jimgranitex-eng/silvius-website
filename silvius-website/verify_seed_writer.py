import sqlite3

conn = sqlite3.connect('empire_customers.db')
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ?", ('Culinary Arts & Recipes',))
count = cur.fetchone()[0]
cur.execute("SELECT id, created_at FROM content_reservoir WHERE niche_topic = ? ORDER BY created_at DESC LIMIT 5", ('Culinary Arts & Recipes',))
rows = cur.fetchall()
conn.close()
with open('verify_seed.txt', 'w', encoding='utf-8') as f:
    f.write(str(count) + '\n')
    for r in rows:
        f.write(f"{r[0]}\t{r[1]}\n")
print('Wrote verify_seed.txt')
