# Setup script for Windows development environment
# - Ensures Python version is suitable (recommended 3.11)
# - Creates a venv at .venv
# - Upgrades pip/setuptools/wheel
# - Installs requirements with --prefer-binary

param()

Write-Host "Running setup-windows.ps1 from: $(Get-Location)"

# Ensure script runs from repo root where requirements.txt exists
if (-not (Test-Path -Path "requirements.txt")) {
    Write-Host "ERROR: requirements.txt not found in current directory. Please run this script from the project root." -ForegroundColor Red
    exit 1
}

# Check Python
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    Write-Host "ERROR: 'python' not found in PATH. Install Python 3.11 and re-run." -ForegroundColor Red
    exit 2
}

$versionInfo = & python -c "import sys; print('.'.join(map(str, sys.version_info[:3])))"
Write-Host "Detected Python version: $versionInfo"

$parts = $versionInfo -split '\.' | ForEach-Object { [int]$_ }
if ($parts[0] -lt 3 -or ($parts[0] -eq 3 -and $parts[1] -lt 11)) {
    Write-Warning "Python 3.11+ is recommended. Consider installing Python 3.11 to avoid native build failures for some packages."
}

# Create venv
if (-not (Test-Path -Path ".\.venv")) {
    Write-Host "Creating virtualenv at .\.venv"
    python -m venv .\.venv
}

# Activate venv for this session
$activate = Join-Path (Resolve-Path .\.venv) "Scripts\Activate.ps1"
if (Test-Path $activate) {
    Write-Host "Activating virtualenv..."
    & $activate
} else {
    Write-Warning "Activation script not found at $activate"
}

Write-Host "Upgrading pip, setuptools, wheel..."
python -m pip install --upgrade pip setuptools wheel

Write-Host "Installing requirements using --prefer-binary (will prefer wheels when available)."
try {
    python -m pip install --prefer-binary -r requirements.txt
} catch {
    Write-Error "pip install failed. See output above. If you see compilation errors for grpcio, pydantic-core, or other native packages, install the Visual Studio Build Tools (C++), and Rust toolchain (for pyo3/pyo bindings)."
    Write-Host "Helpful links:"
    Write-Host "- Visual Studio Build Tools: https://aka.ms/buildtools"
    Write-Host "- Rust (rustup): https://www.rust-lang.org/tools/install"
    exit 3
}

Write-Host "Setup completed (or reported above). To activate the venv in new shells: .\.venv\Scripts\Activate.ps1"
