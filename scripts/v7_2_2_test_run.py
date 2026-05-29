#!/usr/bin/env python3
"""
Helper for V7.2.2 smoke test workflow:
- Optionally wait until /api/health reports version containing 'v7.2.2'
- Purge reservoir (uses public convenience key)
- Trigger generation via /api/cron/trigger for a given topic
- Optionally call /api/admin/seed-status if ADMIN API key is supplied

Usage:
    python scripts/v7_2_2_test_run.py --base-url https://silvius.world --topic Lifestyle

Optional env/API key usage:
    ADMIN_API_KEY=xxx python scripts/v7_2_2_test_run.py --admin-key xxx

"""

import argparse
import os
import time
import sys
import requests
from urllib.parse import urljoin

DEFAULT_BASE = "https://silvius.world"
DEFAULT_PURGE_KEY = os.environ.get("ADMIN_API_KEY", "")
TARGET_VERSION = "v7.2.2"


def join(base, path):
    return urljoin(base.rstrip('/') + '/', path.lstrip('/'))


def get_health(base, timeout=8):
    try:
        r = requests.get(join(base, '/api/health'), timeout=timeout)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        return {'error': str(e), 'ok': False}


def wait_for_version(base, target=TARGET_VERSION, timeout=300, interval=5):
    started = time.time()
    while True:
        if time.time() - started > timeout:
            return False, None
        h = get_health(base)
        if isinstance(h, dict):
            ver = h.get('version')
            if ver and target in str(ver):
                return True, h
        time.sleep(interval)


def purge_reservoir(base, purge_key=DEFAULT_PURGE_KEY):
    try:
        url = join(base, "/api/admin/purge-reservoir")
        headers = {'X-Admin-Key': purge_key} if purge_key else {}
        r = requests.get(url, headers=headers, timeout=10)
        return r.status_code, r.text
    except Exception as e:
        return 500, str(e)


def trigger_cron(base, topic='Lifestyle'):
    try:
        url = join(base, '/api/cron/trigger')
        r = requests.post(url, json={'topic': topic}, timeout=30)
        return r.status_code, r.text
    except Exception as e:
        return 500, str(e)


def seed_status(base, admin_key):
    try:
        url = join(base, '/api/admin/seed-status')
        headers = {'X-Admin-Key': admin_key} if admin_key else {}
        r = requests.get(url, headers=headers, timeout=10)
        return r.status_code, r.text
    except Exception as e:
        return 500, str(e)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--base-url', default=DEFAULT_BASE)
    p.add_argument('--purge-key', default=DEFAULT_PURGE_KEY)
    p.add_argument('--topic', default='Lifestyle')
    p.add_argument('--admin-key', default=None)
    p.add_argument('--wait-for-live', action='store_true', default=False,
                   help='Poll /api/health until target version appears before proceeding')
    p.add_argument('--timeout', type=int, default=300)
    p.add_argument('--interval', type=int, default=5)

    args = p.parse_args()

    base = args.base_url

    if args.wait_for_live:
        print(f"Waiting up to {args.timeout}s for {TARGET_VERSION} at {base}/api/health...")
        ok, h = wait_for_version(base, TARGET_VERSION, timeout=args.timeout, interval=args.interval)
        if not ok:
            print(f"NOT_LIVE_WITHIN_WINDOW (timeout={args.timeout}s)")
            sys.exit(2)
        print("LIVE_DETECTED::" + str(h.get('version')))
    else:
        print("Skipping wait-for-live; continuing to purge+trigger using provided base-url.")

    print('\n1) Purging reservoir...')
    code, body = purge_reservoir(base, args.purge_key)
    print('PURGE ->', code)
    print(body)

    print('\n2) Triggering generation (cron/trigger) for topic:', args.topic)
    code2, body2 = trigger_cron(base, args.topic)
    print('CRON_TRIGGER ->', code2)
    print(body2)

    if args.admin_key:
        print('\n3) Fetching admin seed-status using provided admin key')
        s_code, s_body = seed_status(base, args.admin_key)
        print('SEED_STATUS ->', s_code)
        print(s_body)
    else:
        print('\n3) No admin key provided — to inspect reservoir counts or last row, use admin UI or set ADMIN_API_KEY and re-run with --admin-key.')

    print('\nDone. Manually inspect the latest issue in the VIP Portal or admin UI to verify length and contrast.')


if __name__ == '__main__':
    main()
