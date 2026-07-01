"""Deep audit of Silvius database."""
import sqlite3, os, sys

db_path = os.environ.get('SILVIUS_DB_PATH', 'silvius_data.db')
if not os.path.exists(db_path):
    print("No database found at", db_path)
    sys.exit(1)

conn = sqlite3.connect(db_path)
cur = conn.cursor()

print("=" * 70)
print("SILVIUS DATABASE DEEP AUDIT")
print("=" * 70)

# All tables
cur.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
tables = cur.fetchall()
print("\n=== TABLES ===")
for t in tables:
    name = t[0]
    cur.execute('SELECT COUNT(*) FROM [%s]' % name)
    cnt = cur.fetchone()[0]
    print("  %s: %d rows" % (name, cnt))

# Delivery logs
print("\n=== DELIVERY LOGS (last 10) ===")
try:
    cur.execute('SELECT id, target_email, subject, status, provider_response, created_at FROM delivery_logs ORDER BY id DESC LIMIT 10')
    for r in cur.fetchall():
        print("  #%d | %s | %s | %s | %s" % (r[0], r[1] or '', (r[2] or '')[:40], r[3] or '', r[5] or ''))
except Exception as e:
    print("  Error: %s" % e)

# Delivery stats
print("\n=== DELIVERY STATS ===")
try:
    cur.execute("SELECT status, COUNT(*) FROM delivery_logs GROUP BY status")
    for r in cur.fetchall():
        print("  %s: %d" % (r[0], r[1]))
except Exception as e:
    print("  Error: %s" % e)

# Content reservoir
print("\n=== CONTENT RESERVOIR (last 5) ===")
try:
    cur.execute('SELECT id, niche_topic, is_used, created_at FROM content_reservoir ORDER BY id DESC LIMIT 5')
    for r in cur.fetchall():
        print("  #%d | %s | used=%s | %s" % (r[0], r[1] or '', r[2] or 0, r[3] or ''))
except Exception as e:
    print("  Error: %s" % e)

# Reservoir stats
print("\n=== RESERVOIR STATS ===")
try:
    cur.execute("SELECT niche_topic, COUNT(*), SUM(CASE WHEN is_used=0 THEN 1 ELSE 0 END) as ready FROM content_reservoir GROUP BY niche_topic")
    for r in cur.fetchall():
        print("  %s: %d total, %d ready" % (r[0], r[1], r[2]))
except Exception as e:
    print("  Error: %s" % e)

# App settings
print("\n=== APP SETTINGS ===")
try:
    cur.execute('SELECT key, value FROM app_settings')
    for r in cur.fetchall():
        val = (r[1] or '')[:80]
        print("  %s = %s" % (r[0], val))
except Exception as e:
    print("  Error: %s" % e)

# Subscribers
print("\n=== SUBSCRIBERS ===")
try:
    cur.execute('SELECT id, email, plan, status, topic_preference, created_at FROM subscribers ORDER BY id DESC LIMIT 5')
    for r in cur.fetchall():
        print("  #%d | %s | %s | %s | %s | %s" % (r[0], r[1] or '', r[2] or '', r[3] or '', r[4] or '', r[5] or ''))
except Exception as e:
    print("  Error: %s" % e)

# Legal reviews
print("\n=== LEGAL REVIEWS (last 5) ===")
try:
    cur.execute('SELECT id, topic, status, compliance_score, notes, checked_at FROM legal_reviews ORDER BY id DESC LIMIT 5')
    for r in cur.fetchall():
        print("  #%d | %s | %s | score=%s | %s | %s" % (r[0], r[1] or '', r[2] or '', r[3] or 0, (r[4] or '')[:50], r[5] or ''))
except Exception as e:
    print("  Error: %s" % e)

# Agent audit
print("\n=== AGENT AUDIT (last 5) ===")
try:
    cur.execute('SELECT id, agent, task, source, reason, timestamp FROM agent_audit ORDER BY id DESC LIMIT 5')
    for r in cur.fetchall():
        print("  #%d | %s | %s | %s | %s | %s" % (r[0], r[1] or '', (r[2] or '')[:40], r[3] or '', (r[4] or '')[:40], r[5] or ''))
except Exception as e:
    print("  Error: %s" % e)

# Schema info
print("\n=== SCHEMA INFO ===")
cur.execute("PRAGMA user_version")
sv = cur.fetchone()[0]
print("  Schema version: %d" % sv)
cur.execute("PRAGMA integrity_check")
ic = cur.fetchone()[0]
print("  Integrity: %s" % ic)

conn.close()
print("\n" + "=" * 70)
print("AUDIT COMPLETE")
print("=" * 70)