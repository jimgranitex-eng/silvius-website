import sqlite3
import html
import re
import sys
from pathlib import Path

DB = Path(__file__).resolve().parents[1] / 'empire_customers.db'
if not DB.exists():
    print('DB not found:', DB)
    sys.exit(1)

conn = sqlite3.connect(str(DB))
conn.row_factory = sqlite3.Row
cur = conn.cursor()

# Basic stats
cur.execute("SELECT COUNT(*) as cnt FROM content_reservoir")
cnt = cur.fetchone()['cnt']
print('content_reservoir rows:', cnt)

# Fetch latest 10 rows
cur.execute("SELECT id, niche_topic, finished_newsletter, is_used, created_at FROM content_reservoir ORDER BY id DESC LIMIT 10")
rows = cur.fetchall()

if not rows:
    print('No rows found in content_reservoir')
    sys.exit(0)

for r in rows:
    rid = r['id']
    topic = r['niche_topic']
    is_used = r['is_used']
    created = r['created_at']
    html_text = r['finished_newsletter'] or ''
    snippet = (html_text[:500] + '...') if len(html_text) > 500 else html_text
    img_tags = len(re.findall(r'<img\s+[^>]*src=', html_text, flags=re.IGNORECASE))
    google_proxy = len(re.findall(r'googleusercontent|news.google.com|gstatic.com', html_text, flags=re.IGNORECASE))
    escaped_anchors = len(re.findall(r'&lt;a\s', html_text, flags=re.IGNORECASE))
    issue_headers = len(re.findall(r'ISSUE\s*\|', html_text, flags=re.IGNORECASE))
    print('\n--- ROW ID:', rid, 'topic:', topic, 'is_used:', is_used, 'created:', created)
    print('imgs:', img_tags, 'google_proxy_urls:', google_proxy, 'escaped_anchors:', escaped_anchors, 'issue_headers:', issue_headers)
    print('snippet:\n', snippet[:800])

    # If images present, print first few srcs
    img_srcs = re.findall(r'<img\s+[^>]*src=["\']?([^"\'>\s]+)', html_text, flags=re.IGNORECASE)
    if img_srcs:
        print('first image srcs:')
        for s in img_srcs[:5]:
            print(' -', s)

conn.close()

# Write the latest full HTML to a file for inspection
try:
    latest = rows[0]
    out_path = Path(__file__).resolve().parents[1] / 'scripts' / 'latest_issue.html'
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(latest['finished_newsletter'] or '')
    print('\nWrote full latest finished_newsletter to:', out_path)
except Exception as e:
    print('Failed to write latest_issue.html:', e)
