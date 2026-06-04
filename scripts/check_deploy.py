import time
import requests

uri = 'https://silvius.world/api/health'
tries = 12
for i in range(1, tries + 1):
    try:
        r = requests.get(uri, timeout=8)
        j = None
        try:
            j = r.json()
        except Exception:
            print(f"ATTEMPT {i}: non-json response status={r.status_code}")
            time.sleep(5)
            continue
        ver = j.get('version') if isinstance(j, dict) else None
        ok = j.get('ok') if isinstance(j, dict) else None
        if ver and 'v7.2.2' in str(ver):
            print('LIVE_DETECTED::' + str(ver))
            raise SystemExit(0)
        print(f"ATTEMPT {i}: version={ver or 'not found'} | ok={ok}")
    except Exception as e:
        print(f"ATTEMPT {i}: error: {e}")
    time.sleep(5)
print('NOT_LIVE_WITHIN_WINDOW')
raise SystemExit(2)
