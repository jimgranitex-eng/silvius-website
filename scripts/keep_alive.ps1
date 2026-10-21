# keep_alive.ps1 — Render wake + health ping (no newsletter touch)
# Run on any always-on box (your PC Task Scheduler every 5m, or UptimeRobot).
# It just GETs /ping and /api/health read-only. No DB writes, no delivery.
param(
  [string]$BaseUrl = "https://silvius.world",
  [int]$TimeoutSec = 10
)
$ErrorActionPreference = "SilentlyContinue"
function Ping($url) {
  try {
    $r = Invoke-WebRequest -Uri $url -TimeoutSec $TimeoutSec -UseBasicParsing
    $ok = $r.StatusCode -ge 200 -and $r.StatusCode -lt 300
    $ms = if ($r.Headers.'X-Response-Time') { $r.Headers.'X-Response-Time' } else { "-" }
    Write-Host "$(Get-Date -Format s)  $url  $($r.StatusCode)  OK=$ok  $ms"
    return $ok
  } catch {
    Write-Host "$(Get-Date -Format s)  $url  ERR $($_.Exception.Message)" -ForegroundColor Red
    return $false
  }
}
$ok1 = Ping "$BaseUrl/ping"
$ok2 = Ping "$BaseUrl/api/health"
if (-not $ok1 -and -not $ok2) { exit 1 }
# Optional: log monitoring snapshot locally (read-only)
try {
  $h = Invoke-RestMethod -Uri "$BaseUrl/api/health" -TimeoutSec $TimeoutSec
  Write-Host " health: reservoir=$($h.telemetry.reservoir_depth) subs=$($h.telemetry.subscriber_base) state=$($h.system_state)"
} catch {}
