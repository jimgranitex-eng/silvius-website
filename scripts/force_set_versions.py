"""Utility: Force-update the CURRENT_ENGINE_VERSION and CURRENT_NEWSLETTER_VERSION
in app.py to the requested version with an ISO timestamp.

Usage: python scripts/force_set_versions.py [timestamp]
If timestamp is omitted, uses current UTC time.
"""
import sys
import io
from datetime import datetime
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_PY = os.path.join(ROOT, 'app.py')

def main():
    ts = None
    if len(sys.argv) > 1:
        ts = sys.argv[1]
    else:
        ts = datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%SZ')

    new_version = f"v7.3.3 | {ts} | stable"

    try:
        with io.open(APP_PY, 'r', encoding='utf-8') as f:
            data = f.read()
    except Exception as e:
        print(f"Failed to read {APP_PY}: {e}")
        return 2

    replaced = False
    old1 = 'CURRENT_ENGINE_VERSION = '
    if 'CURRENT_ENGINE_VERSION' in data:
        import re
        data, n1 = re.subn(r"CURRENT_ENGINE_VERSION\s*=\s*\".*?\"", f'CURRENT_ENGINE_VERSION = \"{new_version}\"', data, count=1)
        if n1:
            replaced = True

    if 'CURRENT_NEWSLETTER_VERSION' in data:
        import re
        data, n2 = re.subn(r"CURRENT_NEWSLETTER_VERSION\s*=\s*\".*?\"", f'CURRENT_NEWSLETTER_VERSION = \"{new_version}\"', data, count=1)
        if n2:
            replaced = True

    if not replaced:
        print('No version constants found to replace in app.py')
        return 1

    try:
        with io.open(APP_PY, 'w', encoding='utf-8') as f:
            f.write(data)
        print(f'Updated app.py versions to {new_version}')
        return 0
    except Exception as e:
        print(f'Failed to write {APP_PY}: {e}')
        return 3

if __name__ == '__main__':
    sys.exit(main())
