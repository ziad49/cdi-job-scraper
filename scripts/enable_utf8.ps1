# Keep this PowerShell 5.1-compatible file ASCII-only. Runtime text is UTF-8.
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::InputEncoding = $Utf8NoBom
[Console]::OutputEncoding = $Utf8NoBom
$global:OutputEncoding = $Utf8NoBom
& chcp.com 65001 *> $null

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:LANG = "C.UTF-8"
$env:LC_ALL = "C.UTF-8"

$Utf8WslNames = @("PYTHONUTF8", "PYTHONIOENCODING", "LANG", "LC_ALL")
$WslEntries = @($env:WSLENV -split ":" | Where-Object { $_ })
foreach ($Name in $Utf8WslNames) {
    $Exists = $WslEntries | Where-Object { ($_ -split "/")[0] -eq $Name }
    if (-not $Exists) { $WslEntries += $Name }
}
$env:WSLENV = $WslEntries -join ":"
