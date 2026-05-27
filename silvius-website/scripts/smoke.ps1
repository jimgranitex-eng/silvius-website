# Smoke tests for local dev server
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location (Join-Path $scriptDir '..')
Write-Host "Running smoke tests against http://localhost:10000"
$urls = @('http://localhost:10000/api/health','http://localhost:10000/api/system-status')
foreach ($u in $urls) {
    try {
        $r = Invoke-RestMethod -Uri $u -Method Get -ErrorAction Stop
        Write-Host "OK: $u"
        $r | ConvertTo-Json -Depth 5 | Write-Host
    } catch {
        Write-Host "ERR: $u -> $_"
    }
}
# protected endpoint - requires admin key header (devkey)
try {
    $r = Invoke-RestMethod -Uri 'http://localhost:10000/api/admin/last-emails' -Headers @{ 'X-Admin-Key'='devkey' } -Method Get -ErrorAction Stop
    Write-Host "OK: /api/admin/last-emails"
    $r | ConvertTo-Json -Depth 5 | Write-Host
} catch {
    Write-Host "ERR: /api/admin/last-emails -> $_"
}
# POST to keyless test endpoint
$body = @{ command = 'Send a victory email to you@example.com about the Silvius Empire'; send_email = $true; email = 'you@example.com' } | ConvertTo-Json
try {
    $r = Invoke-RestMethod -Uri 'http://localhost:10000/api/office/issue-order-test' -Method Post -Body $body -ContentType 'application/json' -ErrorAction Stop
    Write-Host "OK: /api/office/issue-order-test"
    $r | ConvertTo-Json -Depth 5 | Write-Host
} catch {
    Write-Host "ERR: /api/office/issue-order-test -> $_"
}
