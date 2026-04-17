# start-dev-server.ps1
# =====================================================================
# Starts the Flask built-in development server from the repo root.
# Use this for LOCAL DEVELOPMENT ONLY — not production.
#
# Usage:
#   From project root:   powershell -ExecutionPolicy Bypass -File .\scripts\start-dev-server.ps1
#   Or double-click in Explorer.
#
# Access:
#   Storefront : http://localhost:10000/
#   Admin      : http://localhost:10000/admin.html
#   Health     : http://localhost:10000/api/health
#   Debug cfg  : http://localhost:10000/api/admin/debug-config  (X-Admin-Key: devkey)
# =====================================================================

$repoRoot = Split-Path $PSScriptRoot -Parent
Push-Location $repoRoot

# ---- Dev environment defaults (override before running to change) ----
if (-not $env:ADMIN_API_KEY)     { $env:ADMIN_API_KEY      = 'devkey' }
if (-not $env:JWT_COOKIE_SECURE) { $env:JWT_COOKIE_SECURE  = '0' }
if (-not $env:ALLOW_KEYLESS_TEST){ $env:ALLOW_KEYLESS_TEST  = '1' }
if (-not $env:ALLOW_SIMULATE_DELIVERY) { $env:ALLOW_SIMULATE_DELIVERY = '1' }
if (-not $env:SIMULATE_DELIVERY) { $env:SIMULATE_DELIVERY   = '1' }
if (-not $env:PORT)              { $env:PORT                = '10000' }

Write-Host ""
Write-Host "=============================================" -ForegroundColor Cyan
Write-Host "  Silvius Empire — DEV SERVER" -ForegroundColor Cyan
Write-Host "=============================================" -ForegroundColor Cyan
Write-Host "  Repo root       : $repoRoot"
Write-Host "  ADMIN_API_KEY   : $env:ADMIN_API_KEY"
Write-Host "  ALLOW_KEYLESS   : $env:ALLOW_KEYLESS_TEST"
Write-Host "  ALLOW_SIM_DELIV : $env:ALLOW_SIMULATE_DELIVERY"
Write-Host "  SIMULATE_DELIVERY: $env:SIMULATE_DELIVERY"
Write-Host "  PORT            : $env:PORT"
Write-Host ""
Write-Host "  Storefront  -> http://localhost:$env:PORT/" -ForegroundColor Green
Write-Host "  Admin panel -> http://localhost:$env:PORT/admin.html" -ForegroundColor Green
Write-Host "  Health      -> http://localhost:$env:PORT/api/health" -ForegroundColor Green
Write-Host ""
Write-Host "  Press Ctrl+C to stop." -ForegroundColor Yellow
Write-Host "=============================================" -ForegroundColor Cyan
Write-Host ""

# Use Flask dev server (auto-reload on file changes)
$env:FLASK_APP = 'app.py'
$env:FLASK_ENV = 'development'
python -m flask run --host=0.0.0.0 --port=$env:PORT

Pop-Location
