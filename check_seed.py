import logging
import sqlite3

logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')

conn = sqlite3.connect('empire_customers.db')
cur = conn.cursor()
cur.execute("SELECT COUNT(*) FROM content_reservoir WHERE niche_topic = ?", ('Culinary Arts & Recipes',))
count = cur.fetchone()[0]
cur.execute("SELECT id, created_at FROM content_reservoir WHERE niche_topic = ? ORDER BY created_at DESC LIMIT 5", ('Culinary Arts & Recipes',))
rows = cur.fetchall()
conn.close()
logging.info(count)
for r in rows:
    logging.info(repr(r))
