param(
    [Parameter(Position = 0)]
    [string]$Agent = "codex"
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
. "$Root\scripts\enable_utf8.ps1"
Set-Location $Root

function Normalize-Agent([string]$Value) {
    $candidate = if ($null -eq $Value) { "" } else { $Value.Trim().ToLowerInvariant() }
    $candidate = ($candidate -replace "[^a-z0-9_-]+", "-").Trim([char]'-')
    if ([string]::IsNullOrWhiteSpace($candidate)) {
        return "codex"
    }
    return $candidate
}

$Agent = Normalize-Agent $Agent

# ── Kill orphaned Chrome processes before acquiring a new session ─────────────
if (Test-Path "$Root\gc_browsers.ps1") {
    Write-Host "[agent] Running browser GC for $Agent..."
    & "$Root\gc_browsers.ps1" -Agent $Agent -ErrorAction SilentlyContinue
}

Write-Host "[agent] Reserving an offer for $Agent..."
$claimOutput = & python pipeline.py claim --agent $Agent --json 2>&1
if ($LASTEXITCODE -ne 0 -and -not $claimOutput) {
    throw "pipeline.py claim failed (no output)"
}

# Extract the JSON line (logger may emit INFO lines before it)
$claimJson = ($claimOutput | Where-Object { $_ -match '^\s*\{' } | Select-Object -Last 1)
if (-not $claimJson) {
    throw "pipeline.py claim returned no JSON line. Full output: $claimOutput"
}

try {
    $offer = $claimJson | ConvertFrom-Json
} catch {
    throw "pipeline.py claim JSON parse failed: $claimJson"
}

if ($offer.status -eq "NO_OFFER_AVAILABLE") {
    Write-Host "[agent] No offer available for $Agent."
    exit 2
}

Write-Host "[agent] Starting browsers..."
try {
    & bash start_browsers.sh all $Agent
    if ($LASTEXITCODE -ne 0) {
        throw "start_browsers.sh failed"
    }

    Write-Host "[agent] Generating LDM and copying files..."
    $ldmArgs = @(
        "helpers.py",
        "ldm",
        $offer.entreprise,
        $offer.poste,
        "--page-id",
        $offer.page_id,
        "--agent",
        $Agent,
        "--copy"
    )
    if ($offer.ville) {
        $ldmArgs += @("--ville", $offer.ville)
    }
    & python @ldmArgs
    if ($LASTEXITCODE -ne 0) {
        throw "helpers.py ldm failed"
    }

    Write-Host ""
    Write-Host "[agent] Ready:"
    Write-Host "  page_id: $($offer.page_id)"
    Write-Host "  company : $($offer.entreprise)"
    Write-Host "  title   : $($offer.poste)"
    Write-Host "  sandbox : $($offer.sandbox)"
    Write-Host "  cdp     : $($offer.cdp_port)"
    Write-Host "  wttj    : $($offer.sessions.wttj)"
    Write-Host "  hw      : $($offer.sessions.hellowork)"
    Write-Host ""
    Write-Host "Next: use playwright-cli in the visible Chrome and submit only when ready."
}
catch {
    & python pipeline.py release $offer.page_id --agent $Agent --force | Out-Null
    throw
}
