Development setup (Windows)

1) Recommended: use Python 3.11 for best wheel availability.

2) Copy `.env.example` to `.env` and set at least:
- `ADMIN_API_KEY`
- `DB_PATH` (optional; defaults to `silvius_data.db`)
- `RESEND_API_KEY` (required for live sends). If omitted, delivery is blocked by default.
	To explicitly allow simulated sends for local testing set `ALLOW_SIMULATE_DELIVERY=1` (not recommended in production).
- `REDIS_URL` (optional unless running Celery workers)

3) From project root run (PowerShell):

```powershell
Set-Location C:\path\to\silvius-website
.\scripts\setup-windows.ps1
```

4) If installation fails with native build errors, install:
- Visual Studio Build Tools (C++ workload): https://aka.ms/buildtools
- Rust toolchain (rustup): https://www.rust-lang.org/tools/install

5) Runtime authority
- Primary runtime entrypoint is `app.py`.
- `origin_app.py` is legacy/reference and should not be used as the active server entrypoint.
- Set `SKIP_INIT_SEED=1` for smoke tests and CI when you do not want network-backed seeding during import.

6) Pre-push validation sequence

```powershell
Set-Location C:\path\to\silvius-website
$env:ADMIN_API_KEY = 'your-test-admin-key'
$env:SKIP_INIT_SEED = '1'
python scripts\find_markers.py
python pre_deploy_test.py
python -m unittest discover -s tests -v
python scripts\smoke_check.py
```

If any command fails, fix before pushing.
