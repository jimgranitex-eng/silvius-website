Development setup (Windows)

1) Recommended: use Python 3.11 for best wheel availability.

2) From project root run (PowerShell):

```powershell
Set-Location C:\path\to\silvius-website
.\scripts\setup-windows.ps1
```

3) If installation fails with native build errors (e.g. grpcio, pydantic-core), install:
- Visual Studio Build Tools (C++ workload): https://aka.ms/buildtools
- Rust toolchain (rustup): https://www.rust-lang.org/tools/install

After installing those, re-run the setup script.

4) Runtime authority
- Primary runtime entrypoint is `app.py`.
- `origin_app.py` is legacy/reference and should not be used as the active server entrypoint.

5) Pre-push validation sequence

```powershell
Set-Location C:\path\to\silvius-website
python scripts\find_markers.py
python pre_deploy_test.py
python scripts\smoke_check.py
```

If any command fails, fix before pushing.
