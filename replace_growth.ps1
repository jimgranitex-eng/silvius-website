$content = Get-Content 'C:\x\silvius-website\templates\admin.html' -Raw
$idx = $content.IndexOf('<!-- GROWTH TAB -->')
if ($idx -ge 0) {
    $endIdx = $content.IndexOf('<!-- CUSTOMER SERVICE TAB -->', $idx)
    if ($endIdx -ge 0) {
        $new = Get-Content 'C:\x\silvius-website\templates\admin_growth_patch.html' -Raw
        $content = $content.Remove($idx, $endIdx - $idx).Insert($idx, $new)
        Set-Content -Path 'C:\x\silvius-website\templates\admin.html' -Value $content -NoNewline
        Write-Host 'Replacement successful'
    }
}