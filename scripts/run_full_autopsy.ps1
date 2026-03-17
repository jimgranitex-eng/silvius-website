# Run full autopsy: refill, morning prep, AI diagnostics, trial signup, inspect DB
# Usage: Open PowerShell in project root and run: .\scripts\run_full_autopsy.ps1

$ErrorActionPreference = 'Stop'
Write-Host "Starting full autopsy script..."

# Ensure we're in project root where app.py exists
if (-Not (Test-Path ./app.py)) {
    Write-Host "Warning: app.py not found in current directory. Please cd to project root." -ForegroundColor Yellow
}

# Show Flask creation lines
Write-Host "Searching for Flask(...) in Python files..."
Get-ChildItem -Path . -Filter *.py -Recurse | ForEach-Object {
    Select-String -Path $_.FullName -Pattern "Flask\(" -SimpleMatch | ForEach-Object {
        Write-Host "Found in:" $_.Path `n $_.Line -ForegroundColor Cyan
    }
}

# Optional: start the app (background)
$startedApp = $false
if (Test-Path ./app.py) {
    try {
        Write-Host "Starting app.py in background (python app.py)..."
        $proc = Start-Process -FilePath python -ArgumentList "app.py" -PassThru
        Start-Sleep -Seconds 4
        if (!$proc.HasExited) { $startedApp = $true; Write-Host "App started (PID $($proc.Id))." -ForegroundColor Green }
    } catch {
        Write-Host "Could not start app automatically: $_" -ForegroundColor Yellow
    }
}

# Read ADMIN_API_KEY from env
$adminKey = $env:ADMIN_API_KEY
if (-not $adminKey) { Write-Host "ADMIN_API_KEY not set in environment." -ForegroundColor Yellow }

# 1) Refill reservoir (refill_tank.py)
Write-Host "Running refill_tank.py to seed reservoir..."
try {
    python -u refill_tank.py | Select-String -Pattern "GENERATED_BRIEF_PREVIEW|Banked article|Refill complete" -AllMatches | ForEach-Object { Write-Host $_.Line }
} catch {
    Write-Host "refill_tank.py failed: $_" -ForegroundColor Red
}

# 2) Run Morning Prep locally
Write-Host "Running morning prep (scripts/run_morning_prep_local.py)..."
try {
    python scripts/run_morning_prep_local.py | ForEach-Object { Write-Host $_ }
} catch {
    Write-Host "Morning prep script failed: $_" -ForegroundColor Red
}

# 3) Call admin AI diagnostics endpoint
if ($adminKey) {
    Write-Host "Calling /api/admin/ai-diagnostics..."
    try {
        $resp = Invoke-RestMethod -Uri "http://localhost:5000/api/admin/ai-diagnostics?topic=General" -Headers @{ 'X-Admin-Key' = $adminKey }
        Write-Host "DIAGNOSTICS:" -ForegroundColor Cyan
        $resp | ConvertTo-Json -Depth 5 | Write-Host
    } catch {
        Write-Host "Diagnostics call failed: $_" -ForegroundColor Red
    }
} else { Write-Host "Skipping diagnostics endpoint (ADMIN_API_KEY missing)." -ForegroundColor Yellow }

# 4) Trigger a trial signup (requires server running)
Write-Host "Triggering trial signup (requires server on http://localhost:5000)..."
try {
    $body = @{ email = "test+ai@local"; preferred_topic = "General" } | ConvertTo-Json
    $resp = Invoke-RestMethod -Uri "http://localhost:5000/start-trial" -Method Post -Body $body -ContentType 'application/json'
    Write-Host "start-trial response:" -ForegroundColor Cyan
    $resp | ConvertTo-Json -Depth 5 | Write-Host
} catch {
    Write-Host "start-trial failed: $_" -ForegroundColor Yellow
}

# 5) Inspect reservoir
Write-Host "Inspecting content_reservoir..."
try {
    python scripts/inspect_reservoir.py | ForEach-Object { Write-Host $_ }
} catch {
    Write-Host "inspect_reservoir.py failed: $_" -ForegroundColor Red
}

# Cleanup: inform how to stop the app if we started it
if ($startedApp -and $proc) {
    Write-Host "App started earlier as PID $($proc.Id). To stop it: Stop-Process -Id $($proc.Id)" -ForegroundColor Yellow
}

Write-Host "Full autopsy script complete. Paste any important output back to the helper for analysis." -ForegroundColor Green
