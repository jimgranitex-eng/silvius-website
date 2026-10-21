# Keep-Alive — prevent Render sleep (no newsletter code)

Render free tier sleeps after 15 min idle. Scheduler can't run while asleep.
Fix: ping it from outside. Zero code change to newsletter.

## Option 1: UptimeRobot (recommended, free, 2 clicks)
1. https://uptimerobot.com → Add New Monitor
2. Monitor Type: HTTP(s), URL: `https://silvius.world/ping`
3. Interval: 5 minutes
4. Second monitor: URL `https://silvius.world/api/health` (same interval)
Done. Render stays warm, 09:00 delivery fires.

## Option 2: Windows Task Scheduler (your PC)
Runs `scripts/keep_alive.ps1` every 5 min.

```powershell
# One-time: create task every 5m
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -File C:\Users\Natalie\silvius-website\scripts\keep_alive.ps1"
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration ([TimeSpan]::MaxValue)
Register-ScheduledTask -TaskName "SilviusKeepAlive" -Action $action -Trigger $trigger -Description "Ping silvius.world to prevent Render sleep (read-only)"
```

## Option 3: Manual test
```powershell
powershell -File scripts\keep_alive.ps1 -BaseUrl https://silvius.world
```

All three are **read-only** — they never touch `content_reservoir`, `delivery_logs`, or scheduler. Safe with frozen newsletter pipeline.
