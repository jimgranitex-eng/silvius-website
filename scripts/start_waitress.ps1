# Local helper: run Waitress from the REPO ROOT (parent of this scripts/ folder)
# so that `app:app` resolves to app.py at the project root.
# Usage: right-click in VS Code terminal from any folder, or:
#   powershell -ExecutionPolicy Bypass -File scripts\start_waitress.ps1

$repoRoot = Split-Path $PSScriptRoot -Parent
Push-Location $repoRoot

# Set dev defaults if not already set
if (-not $env:ADMIN_API_KEY)     { $env:ADMIN_API_KEY     = 'devkey' }
if (-not $env:JWT_COOKIE_SECURE) { $env:JWT_COOKIE_SECURE = '0' }
if (-not $env:ALLOW_KEYLESS_TEST){ $env:ALLOW_KEYLESS_TEST = '1' }
if (-not $env:ALLOW_SIMULATE_DELIVERY) { $env:ALLOW_SIMULATE_DELIVERY = '0' }
if (-not $env:SIMULATE_DELIVERY) { $env:SIMULATE_DELIVERY = '0' }

Write-Host "[silvius] Working dir : $repoRoot"
Write-Host "[silvius] ADMIN_API_KEY: $env:ADMIN_API_KEY"
if (-not $env:RESEND_API_KEY) {
	Write-Host "[silvius][WARN] RESEND_API_KEY not set — emails will not be sent unless configured." -ForegroundColor Yellow
} else {
	Write-Host "[silvius] RESEND_API_KEY: present" -ForegroundColor Green
}
if (-not $env:SENDER_EMAIL) {
	Write-Host "[silvius][WARN] SENDER_EMAIL not set — configure verified sender for Resend." -ForegroundColor Yellow
} else {
	Write-Host "[silvius] SENDER_EMAIL: $env:SENDER_EMAIL" -ForegroundColor Green
}
Write-Host "[silvius] Starting waitress on port 10000..."

waitress-serve --host=0.0.0.0 --port=10000 app:app

Pop-Location
