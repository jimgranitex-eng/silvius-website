#!/usr/bin/env python3
"""
Scan the repo for simulation/demo markers and optionally replace or report them.
Run: python scripts/remove_simulation.py --report
To auto-apply replacements (CAREFUL): python scripts/remove_simulation.py --apply
"""
import argparse, re, os, shutil

parser = argparse.ArgumentParser()
parser.add_argument('--report', action='store_true', default=False)
parser.add_argument('--apply', action='store_true', default=False)
args = parser.parse_args()

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
patterns = [
    r'SIMULAT', r'SIMULATED', r'DEMO', r'MOCK', r'painted', r'sample_revenue', r'test_revenue'
]

matches = []
for dirpath, dirs, files in os.walk(ROOT):
    if '.git' in dirpath or 'venv' in dirpath or '.venv' in dirpath:
        continue
    for f in files:
        if not f.endswith(('.py', '.md', '.txt', '.yml', '.yaml', '.json')):
            continue
        path = os.path.join(dirpath, f)
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                text = fh.read()
        except Exception:
            continue
        for p in patterns:
            if re.search(p, text, re.IGNORECASE):
                matches.append((path, p))
                if args.apply:
                    # simple safe replacement: comment the matched lines
                    new = re.sub(r'(?i)^.*' + p + r'.*$', lambda m: '# REMOVED-DEMO: ' + m.group(0), text, flags=re.MULTILINE)
                    backup = path + '.bak'
                    shutil.copy2(path, backup)
                    with open(path, 'w', encoding='utf-8') as fh:
                        fh.write(new)
                    print("Applied safe replacement in", path)
                break

if args.report:
    for m in matches:
        print(m[0], '->', m[1])
    print("Found", len(matches), "files with potential demo markers.")
else:
    print("Run with --report to list occurrences or --apply to apply safe replacements.")

# Robust delivery_log dumper that tolerates older/newer schemas.
# Usage: python scripts/dump_delivery_log_fixed.py --db empire_customers.db --limit 200
def dump_delivery_log(db_path, limit):
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("PRAGMA table_info('delivery_log')")
    cols = [r[1] for r in cur.fetchall()]
    if not cols:
        print('No delivery_log table found in', db_path, file=sys.stderr); sys.exit(1)
    preferred = ['id','email','subject','sent_at','status_code','provider_response','rating']
    select_cols = [c for c in preferred if c in cols]
    if not select_cols:
        select_cols = cols
    sql = f"SELECT {', '.join(select_cols)} FROM delivery_log ORDER BY id DESC LIMIT ?"
    try:
        cur.execute(sql, (limit,))
        rows = cur.fetchall()
    except Exception as e:
        print('Error querying delivery_log:', e, file=sys.stderr); sys.exit(1)
    out = []
    for row in rows:
        obj = {}
        for k, v in zip(select_cols, row):
            if k == 'provider_response' and isinstance(v, str):
                try: obj[k] = json.loads(v)
                except Exception: obj[k] = v
            else:
                obj[k] = v
        out.append(obj)
    print(json.dumps(out, indent=2, ensure_ascii=False))

if __name__ == '__main__':
    dump_delivery_log('empire_customers.db', 200)

# Backfill `status_code` in delivery_log from JSON provider_response where possible.
# Run after adding the column with ALTER TABLE.
"""
Backfill `status_code` in delivery_log from JSON provider_response where possible.
Run after adding the column with ALTER TABLE.
"""
import sqlite3, json, sys
db = 'empire_customers.db'
conn = sqlite3.connect(db)
cur = conn.cursor()
cur.execute("PRAGMA table_info('delivery_log')")
cols = [r[1] for r in cur.fetchall()]
if 'status_code' not in cols:
    print("status_code column not found. Run ALTER TABLE first.", file=sys.stderr)
    sys.exit(1)
cur.execute("SELECT id, provider_response FROM delivery_log")
rows = cur.fetchall()
for id_, pr in rows:
    if not pr:
        continue
    try:
        data = json.loads(pr)
        code = data.get('statusCode') or data.get('status') or data.get('status_code') or None
        if code:
            cur.execute("UPDATE delivery_log SET status_code = ? WHERE id = ?", (int(code), id_))
    except Exception:
        continue
conn.commit()
print("Backfill complete.")

from celery import Celery
import os
# Import your actual delivery function; adjust import path to your project structure
# from app import delivery_agent_send
def delivery_agent_send(email, subject, html, text=None):
    # placeholder shim: import actual function when you add this file
    raise NotImplementedError("Wire this to your delivery function.")

celery_app = Celery('silvius', broker=os.getenv('CELERY_BROKER', 'redis://localhost:6379/0'))
@celery_app.task(bind=True, max_retries=5, default_retry_delay=60)
def send_email_task(self, email, subject, html, text=None):
    try:
        delivery_agent_send(email, subject, html, text)
    except Exception as exc:
        raise self.retry(exc=exc)

version: '3'
services:
  redis:
    image: redis:7
    ports:
      - '6379:6379'
  worker:
    build: .
    command: celery -A tasks.celery_app worker --loglevel=info --concurrency=4
    depends_on:
      - redis