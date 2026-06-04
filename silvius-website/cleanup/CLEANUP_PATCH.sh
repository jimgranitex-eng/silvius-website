#!/usr/bin/env pwsh
<#
Safe cleanup patch script (DRY-RUN). This script moves legacy/duplicate files into
`archive/` and prepares commands to untrack local DB files. It does NOT delete any
history or purge git history. Run interactively and review before applying.

Usage (dry-run):
  pwsh -File cleanup\CLEANUP_PATCH.sh -WhatIf

When ready to apply, run without -WhatIf and then create a review PR.
#>

Set-StrictMode -Version Latest
param(
    [switch]$WhatIf
)

$root = (Resolve-Path "$(Split-Path -Parent $MyInvocation.MyCommand.Definition)")
Write-Host "Repository root (script dir):" $root

# Directories to create
$dirs = @('archive\legacy','archive\duplicates')
foreach ($d in $dirs) {
    if (-not (Test-Path $d)) {
        Write-Host "Creating: $d"
        if (-not $WhatIf) { New-Item -ItemType Directory -Force -Path $d | Out-Null }
    } else { Write-Host "Exists: $d" }
}

# Candidate moves (only if present)
$moves = @{
    'origin_app.py' = 'archive\legacy\origin_app.py'
    'Admin007X$.html' = 'archive\legacy\Admin007X$.html'
    '.git_untracked_backup_20260314' = 'archive\duplicates\git_untracked_backup_20260314'
}

foreach ($src in $moves.Keys) {
    if (Test-Path $src) {
        Write-Host "Will move: $src -> $($moves[$src])"
        if (-not $WhatIf) { git mv $src $($moves[$src]) | Out-Null }
    } else { Write-Host "Not present: $src" }
}

# DB files to stop tracking (keep local copies)
$dbs = @('empire_customers.db','silvius.db','silvius_data.db','ci_test_audit.db','tmp_bootstrap_check.db')
foreach ($db in $dbs) {
    if (Test-Path $db) {
        Write-Host "Will untrack from git (keep local): $db"
        if (-not $WhatIf) { git rm --cached $db }
    } else { Write-Host "DB not present: $db" }
}

# Ensure .gitignore has these entries
$gi = '.gitignore'
if (-not (Test-Path $gi)) { New-Item -Path $gi -ItemType File -Force | Out-Null }
foreach ($e in $dbs) {
    if (-not (Select-String -Path $gi -Pattern ([regex]::Escape($e)) -Quiet)) {
        Write-Host "Adding to .gitignore: $e"
        if (-not $WhatIf) { Add-Content -Path $gi -Value $e }
    }
}

Write-Host "When ready: git add -A && git commit -m 'chore(cleanup): archive legacy files and stop tracking local DBs' && git push -u origin <branch>"
