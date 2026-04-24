$root = Get-Item -Path .
$files = Get-ChildItem -Path . -Recurse -Filter *.py -File
$changed = @()
foreach ($f in $files) {
    try {
        $text = Get-Content -Path $f.FullName -Raw -Encoding UTF8
    } catch {
        Write-Host "Skipping $($f.FullName) (read error)"
        continue
    }
    if ($text -notmatch '<<<<<<<') { continue }
    $lines = $text -split "`n"
    $out = @()
    $state = 'normal'
    foreach ($line in $lines) {
        $s = $line.Trim()
        if ($s.StartsWith('<<<<<<<')) { $state = 'skip'; continue }
        if ($state -eq 'skip' -and $s.StartsWith('=======')) { $state = 'keep'; continue }
        if (($state -eq 'skip' -or $state -eq 'keep') -and $s.StartsWith('>>>>>>>')) { $state = 'normal'; continue }
        if ($state -eq 'normal' -or $state -eq 'keep') { $out += $line }
    }
    $bak = $f.FullName + '.bak'
    Copy-Item -Path $f.FullName -Destination $bak -Force
    $out -join "`r`n" | Set-Content -Path $f.FullName -Encoding UTF8
    $changed += $f.FullName
    Write-Host "Resolved: $($f.FullName) -> backup $($bak)"
}
Write-Host "Resolved in $($changed.Count) files"
foreach ($c in $changed) { Write-Host " - $c" }
