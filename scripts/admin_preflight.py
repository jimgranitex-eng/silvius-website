#!/usr/bin/env python3
"""Admin panel preflight checks.

Validates canonical static routes and critical admin API endpoint coverage.
Run from repo root:
    .venv\\Scripts\\python.exe scripts\\admin_preflight.py
"""

import os
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


def main() -> int:
    os.environ.setdefault("ADMIN_API_KEY", "abc")

    try:
        import app  # pylint: disable=import-outside-toplevel
    except Exception as exc:  # pragma: no cover
        print(f"FAIL: cannot import app.py: {exc}")
        return 1

    client = app.app.test_client()

    checks = [
        ("GET /", lambda: client.get("/"), 200),
        ("GET /admin.html", lambda: client.get("/admin.html"), 200),
        ("GET /admin", lambda: client.get("/admin"), 200),
        ("GET /Admin007X$.html", lambda: client.get("/Admin007X$.html"), 200),
        ("GET /static/mini-issue-loader.js", lambda: client.get("/static/mini-issue-loader.js"), 200),
        ("GET /api/admin/system-status", lambda: client.get("/api/admin/system-status", headers={"X-Admin-Key": "abc"}), 200),
        ("GET /api/admin/stats", lambda: client.get("/api/admin/stats", headers={"X-Admin-Key": "abc"}), 200),
        ("GET /api/admin/engine/status", lambda: client.get("/api/admin/engine/status", headers={"X-Admin-Key": "abc"}), 200),
        ("GET /api/fleet/roster", lambda: client.get("/api/fleet/roster", headers={"X-Admin-Key": "abc"}), 200),
    ]

    failed = 0
    for name, fn, expected in checks:
        try:
            resp = fn()
            ok = resp.status_code == expected
            marker = "PASS" if ok else "FAIL"
            print(f"{marker}: {name} -> {resp.status_code} (expected {expected})")
            if not ok:
                failed += 1
        except Exception as exc:  # pragma: no cover
            failed += 1
            print(f"FAIL: {name} -> exception: {exc}")

    if failed:
        print(f"\nRESULT: FAILED ({failed} checks failed)")
        return 1

    print("\nRESULT: PASSED (all checks green)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
