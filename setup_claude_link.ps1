# Silvius External Integration: free-claude-code Setup
$ErrorActionPreference = "Stop"

# Normalize the target path to avoid relative path issues
$rawPath = Join-Path $PSScriptRoot "../external/free-claude-code"
$targetDir = [System.IO.Path]::GetFullPath($rawPath)

if (!(Test-Path $targetDir)) {
    Write-Host "[+] Creating integration directory: $targetDir"
    New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
}

Write-Host "[*] Target Path: $targetDir"
Set-Location $targetDir

# Aggressive cleanup: if .git exists but package.json is missing, it's a failed clone or AV interference
if (Test-Path ".git") {
    if (!(Test-Path "package.json")) {
        Write-Host "[!] Folder appears corrupted (metadata but no files). Performing surgical purge..."
        Set-Location "C:\"
        # Using cmd /c rd to be more aggressive with locked files
        cmd /c "rd /s /q `"$targetDir`""
        New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
        Set-Location $targetDir
    }
}

if (!(Test-Path "package.json")) {
    Write-Host "[+] (Re)cloning free-claude-code repository into $targetDir..."
    # Ensure folder is truly empty before cloning into .
    Get-ChildItem -Path . -Force | Remove-Item -Force -Recurse -ErrorAction SilentlyContinue
    git clone https://github.com/Rishurajgautam24/free-claude-code.git .
} else {
    Write-Host "[*] Repository already exists. Updating..."
    git pull
}

if (!(Test-Path "package.json")) {
    Write-Host "`n[!] DEBUG: Listing current directory contents:"
    Get-ChildItem | Select-Object Name
    Write-Host "`n[!] CRITICAL ERROR: package.json is still missing after git clone."
    Write-Host "[!] This usually means Windows Defender or an Antivirus is blocking/deleting the files."
    Write-Host "[!] ACTION REQUIRED: Temporarily disable Antivirus or add an exclusion for C:\jimgranitex-eng\ and try again."
    return
}

Write-Host "[+] Installing dependencies via npm..."
npm install

if (!(Test-Path ".env")) {
    Write-Host "[+] Creating template .env file..."
    "CLAUDE_SESSION_KEY=your_session_key_here" | Out-File -FilePath ".env" -Encoding utf8
}

Write-Host "[!] Setup complete. You must now add your Claude Session Key to the .env file in $targetDir"
Write-Host "[!] After that, run 'npm start' in the directory to begin."
