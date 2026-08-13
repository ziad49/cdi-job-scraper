param(
    [string]$Agent = "",
    [int]$StaleLockTTLSeconds = 21600,
    [switch]$DryRun
)

$ErrorActionPreference = "SilentlyContinue"
$Root = $PSScriptRoot
. "$Root\scripts\enable_utf8.ps1"
# Profil Chrome dédié au scraper. Surchargeable via $env:BASE_DEBUG_PROFILE.
if ($env:BASE_DEBUG_PROFILE) {
    $BaseDebugProfile = $env:BASE_DEBUG_PROFILE
} else {
    $BaseDebugProfile = Join-Path $env:LOCALAPPDATA "Google\Chrome\DebugProfile"
}

function Write-Action([string]$Msg) {
    if ($DryRun) { Write-Host "[DRY-RUN] $Msg" -ForegroundColor Cyan }
    else          { Write-Host "[GC] $Msg" -ForegroundColor Yellow }
}

# -- 1. Identify DebugProfile paths to target ---------------------------------
$profilePatterns = @()
if ($Agent) {
    $normalized = ($Agent.Trim().ToLowerInvariant() -replace '[^a-z0-9_-]+', '-').Trim('-')
    if ($normalized -eq "solo") {
        $profilePatterns += $BaseDebugProfile
    } else {
        $profilePatterns += "${BaseDebugProfile}-${normalized}"
    }
} else {
    $profilePatterns += $BaseDebugProfile
    Get-ChildItem -Path (Split-Path $BaseDebugProfile) -Directory -Filter "DebugProfile-*" -ErrorAction SilentlyContinue |
        ForEach-Object { $profilePatterns += $_.FullName }
}

# -- 2. Kill matching Chrome processes ----------------------------------------
$killed = 0
Get-WmiObject Win32_Process -Filter "name='chrome.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
    $cmdline = $_.CommandLine
    if (-not $cmdline) { return }
    foreach ($pattern in $profilePatterns) {
        if ($cmdline -like "*$pattern*") {
            Write-Action "Kill chrome.exe PID $($_.ProcessId) (profile: $pattern)"
            if (-not $DryRun) {
                Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
            }
            $killed++
            break
        }
    }
}

if ($killed -eq 0) {
    Write-Host "[GC] No orphaned DebugProfile Chrome processes found." -ForegroundColor Green
} else {
    Write-Host "[GC] Killed $killed Chrome process(es)." -ForegroundColor Yellow
    if (-not $DryRun) { Start-Sleep -Seconds 2 }
}

# -- 3. Clean stale apply-locks -----------------------------------------------
$lockDir = Join-Path $Root ".apply-locks"
if (Test-Path $lockDir) {
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    $stale = 0
    Get-ChildItem -Path $lockDir -Filter "*.lock.json" -ErrorAction SilentlyContinue | ForEach-Object {
        try {
            $data = Get-Content $_.FullName -Raw -Encoding UTF8 | ConvertFrom-Json
            $age = $now - [long]$data.created_at
            if ($Agent -and $data.agent -ne $Agent) { return }
            if ($age -gt $StaleLockTTLSeconds) {
                Write-Action "Remove stale lock $($_.Name) (age: ${age}s, agent: $($data.agent))"
                if (-not $DryRun) { Remove-Item $_.FullName -Force }
                $stale++
            }
        } catch { }
    }
    if ($stale -eq 0) {
        Write-Host "[GC] No stale apply-locks found." -ForegroundColor Green
    } else {
        Write-Host "[GC] Removed $stale stale lock(s)." -ForegroundColor Yellow
    }
} else {
    Write-Host "[GC] .apply-locks/ not found." -ForegroundColor DarkGray
}

# -- 4. Verify CDP ports are free ---------------------------------------------
$agentPorts = @{ "solo" = 9222; "codex" = 9224; "claude" = 9225 }
$checkAgents = if ($Agent) { @($Agent) } else { $agentPorts.Keys }

foreach ($a in $checkAgents) {
    if (-not $agentPorts.ContainsKey($a)) { continue }
    $port = $agentPorts[$a]
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $tcp.Connect("127.0.0.1", $port)
        $tcp.Close()
        Write-Host "[GC] Port $port ($a) is in use (Chrome running or leftover)." -ForegroundColor Red
    } catch {
        Write-Host "[GC] Port $port ($a) is free." -ForegroundColor Green
    }
}
