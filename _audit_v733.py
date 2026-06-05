import sqlite3, os, re

root = os.path.dirname(os.path.abspath(__file__))

print("=" * 60)
print("FULL VERSION AUDIT")
print("=" * 60)

# 1. Check app.py version constants
with open(os.path.join(root, "app.py"), "r", encoding="utf-8") as f:
    content = f.read()

for match in re.finditer(r'CURRENT_ENGINE_VERSION = "(.+?)"', content):
    print("ENGINE_VERSION in app.py: " + match.group(1))
for match in re.finditer(r'CURRENT_NEWSLETTER_VERSION = "(.+?)"', content):
    print("NEWSLETTER_VERSION in app.py: " + match.group(1))

# 2. Check function docstring
for match in re.finditer(r'def generate_premium_newsletter_v7_2.*?"""(.+?)"""'  , content, re.DOTALL):
    print("Newsletter func docstring: " + match.group(1).strip())

# 3. Check logger message inside the function
for match in re.finditer(r'\[ENGINE\] v([\d.]+) (.+?) activated', content):
    print("Newsletter func logger: v" + match.group(1) + " " + match.group(2))

# 4. Check non-AI path logger
for match in re.finditer(r'AI OFF.*?v([\d.]+)', content):
    print("Non-AI path logger: v" + match.group(1))

# 5. Check DB versions
for dbname in ["empire_customers.db", "empire_customers_backup.db"]:
    db = os.path.join(root, dbname)
    if not os.path.exists(db):
        print(dbname + ": NOT FOUND")
        continue
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    try:
        cur.execute("SELECT key, value FROM app_settings WHERE key IN (?, ?)", ("active_engine_version", "active_newsletter_version"))
        for row in cur.fetchall():
            print(dbname + " " + row[0] + ": " + row[1])
    except Exception as e:
        print(dbname + " app_settings error: " + str(e))
    try:
        cur.execute("PRAGMA user_version")
        print(dbname + " PRAGMA user_version: " + str(cur.fetchone()[0]))
    except Exception as e:
        print(dbname + " pragma error: " + str(e))
    try:
        cur.execute("SELECT version, description FROM schema_migrations ORDER BY version")
        for row in cur.fetchall():
            print(dbname + " migration v" + str(row[0]) + ": " + str(row[1]))
    except Exception as e:
        print(dbname + " migrations error: " + str(e))
    # Check ab_version column exists
    try:
        cur.execute("PRAGMA table_info(subscribers)")
        cols = [r[1] for r in cur.fetchall()]
        has_ab = "ab_version" in cols
        print(dbname + " subscribers has ab_version: " + str(has_ab))
    except Exception as e:
        print(dbname + " table_info error: " + str(e))
    conn.close()

# 6. Check which newsletter path is active (AI ON vs OFF)
for match in re.finditer(r'if is_ai_enabled\(\)', content):
    pos = match.start()
    # Find the else block
    after = content[pos:pos+2000]
    if "generate_premium_newsletter_v7_2" in after:
        print("generate_premium_newsletter_v7_2 is in: NON-AI path (else block)")
    else:
        print("generate_premium_newsletter_v7_2 is in: UNKNOWN location")

# 7. Check the AI prompt for old structure keywords
if "EXECUTIVE TAKEAWAY" in content:
    print("AI prompt still contains: EXECUTIVE TAKEAWAY")
if "THE HOOK" in content:
    print("AI prompt still contains: THE HOOK")
if "Follow this exact structure" in content:
    print("AI prompt still contains: Follow this exact structure")
if "Executive Dossier" in content:
    print("AI prompt still contains: Executive Dossier")

# 8. Check paragraph styling
for match in re.finditer(r"margin-bottom:(\d+)px.*?line-height:([\d.]+).*?font-size:([\d.]+)px", content):
    print("Paragraph style: margin-bottom=" + match.group(1) + "px line-height=" + match.group(2) + " font-size=" + match.group(3) + "px")

# 9. Check subscribers schema in app.py
for match in re.finditer(r"CREATE TABLE IF NOT EXISTS subscribers \((.+?)\)", content, re.DOTALL):
    body = match.group(1)
    has_ab = "ab_version" in body
    has_tz = "timezone" in body
    has_pdt = "preferred_delivery_time" in body
    print("Subscribers schema: ab_version=" + str(has_ab) + " timezone=" + str(has_tz) + " preferred_delivery_time=" + str(has_pdt))

print("\n" + "=" * 60)
print("AUDIT COMPLETE")
print("=" * 60)
