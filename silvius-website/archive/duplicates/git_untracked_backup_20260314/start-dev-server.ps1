# Start dev server (Flask builtin) for smoke tests. Use only for local dev.
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location (Join-Path $scriptDir '..')
if (-not (Test-Path '.venv')) { Write-Host '.venv not found, run setup-windows.ps1 first'; exit 1 }
$activate = Join-Path (Resolve-Path .\.venv) 'Scripts\Activate.ps1'
& $activate
# Test env vars: set defaults for local dev
if (-not $env:ADMIN_API_KEY) { $env:ADMIN_API_KEY = 'devkey' }
if (-not $env:JWT_COOKIE_SECURE) { $env:JWT_COOKIE_SECURE = '0' }
if (-not $env:ALLOW_KEYLESS_TEST) { $env:ALLOW_KEYLESS_TEST = '1' }
Write-Host "Starting Flask dev server on http://0.0.0.0:10000 (for smoke tests)"
python -c "from app import app; app.run(host='0.0.0.0', port=10000)"
