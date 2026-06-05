
import sqlite3
import os

db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "empire_customers.db")
conn = sqlite3.connect(db_path)
cur = conn.cursor()

# Check content_reservoir for embedded version strings
cur.execute("SELECT id, niche_topic, is_used, created_at FROM content_reservoir")
rows = cur.fetchall()
print("CONTENT_RESERVOIR ROWS:")
for r in rows:
    print("  id=" + str(r[0]) + " topic=" + str(r[1]) + " used=" + str(r[2]) + " created=" + str(r[3]))

# Check for version strings inside finished_newsletter HTML
cur.execute("SELECT id, finished_newsletter FROM content_reservoir")
rows = cur.fetchall()
for r in rows:
    html = str(r[1]) if r[1] else ""
    # Find version-like strings
    import re
    versions = re.findall(r"v[0-9]+\.[0-9]+[a-z\.]*", html)
    print("  Reservoir id=" + str(r[0]) + " embedded versions: " + str(versions))
    # Find Engine: line
    engine_lines = re.findall(r"Engine:.*?<", html)
    for el in engine_lines:
        print("  Engine stamp: " + el)
    # Find Silvius Empire version line
    empire_lines = re.findall(r"Silvius Empire.*", html)
    for em in empire_lines[:3]:
        print("  Empire stamp: " + em[:120])

# Check user_vault
cur.execute("SELECT COUNT(*) FROM user_vault")
print("user_vault count: " + str(cur.fetchone()[0]))

# Check delivery_log vs delivery_logs
cur.execute("SELECT COUNT(*) FROM delivery_log")
print("delivery_log count: " + str(cur.fetchone()[0]))
cur.execute("SELECT COUNT(*) FROM delivery_logs")
print("delivery_logs count: " + str(cur.fetchone()[0]))

conn.close()
