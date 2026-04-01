Set-StrictMode -Version Latest
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location -Path (Join-Path $scriptDir "..")
Write-Host "Project root: $(Get-Location)"

if (-Not (Test-Path -Path ".\.venv\Scripts\python.exe")) {
    Write-Host ".venv not found in project root. Creating virtualenv..."
    python -m venv .venv
}

$pip = ".\.venv\Scripts\pip.exe"
$python = ".\.venv\Scripts\python.exe"

if (-Not (Test-Path $pip)) {
    Write-Error "pip not found at $pip"
    exit 2
}

Write-Host "Installing requirements into .venv (this may take a minute)..."
& $pip install -r requirements.txt

Write-Host "Checking for merge conflict markers in app.py"
& $python .\scripts\find_markers.py
if ($LASTEXITCODE -ne 0) {
    Write-Error "Conflict marker check failed. Resolve markers before running tests."
    exit $LASTEXITCODE
}

if (-not $env:ADMIN_API_KEY) {
    Write-Error "ADMIN_API_KEY must be set in the environment before running the test suite."
    exit 2
}

$env:SKIP_INIT_SEED = '1'

Write-Host "Running pre_deploy_test.py"
& $python .\pre_deploy_test.py
if ($LASTEXITCODE -ne 0) {
    Write-Error "Pre-deploy check failed."
    exit $LASTEXITCODE
}

Write-Host "Running test_coo.py"
& $python .\scripts\test_coo.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Running test_system_status.py"
& $python .\scripts\test_system_status.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Running check_subscribers.py"
& $python .\scripts\check_subscribers.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Running test_resend.py"
& $python .\scripts\test_resend.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "All tests complete."
