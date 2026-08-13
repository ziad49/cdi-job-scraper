#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Create NTFS junctions to share the agent "brain" between Codex and Claude Code.

.DESCRIPTION
    Junction map (NTFS — no admin, no Developer Mode required):
      .claude/skills  → .agents/skills   (Claude Code reads its own skill dir via junction)
      .claude/memory  → memory/          (optional: if you want Claude to read the shared memory dir)

    Source of truth:
      .agents/skills/   ← committed to Git, canonical skill definitions for Codex
      memory/           ← committed to Git, all shared ATS knowledge and playbooks
      .claude/skills    ← NTFS junction (NOT committed, excluded via .gitignore)
      .claude/memory    ← NTFS junction (NOT committed, excluded via .gitignore)

    Why junctions and not symlinks:
      - Directory junctions work without Developer Mode or elevated rights on Windows 11
      - Git with core.symlinks=false converts file symlinks to text stubs (broken)
      - Junctions are transparent to the OS but NOT followed by Git traversal
      - Files in the junction target are tracked normally via the real path

.EXAMPLE
    .\Setup-Hybrid-Links.ps1
    .\Setup-Hybrid-Links.ps1 -Force         # recreate even if junctions already exist
    .\Setup-Hybrid-Links.ps1 -IncludeMemory # also link .claude/memory → memory/
#>
param(
    [switch]$Force,
    [switch]$IncludeMemory
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root

function Write-Step([string]$Msg) { Write-Host "`n[link] $Msg" -ForegroundColor Cyan }
function Write-OK([string]$Msg)   { Write-Host "  ✓ $Msg" -ForegroundColor Green }
function Write-Warn([string]$Msg) { Write-Host "  ⚠ $Msg" -ForegroundColor Yellow }

function Set-Junction {
    param([string]$JunctionPath, [string]$TargetPath)

    $target = Resolve-Path $TargetPath -ErrorAction SilentlyContinue
    if (-not $target) {
        New-Item -ItemType Directory -Path $TargetPath -Force | Out-Null
        $target = Resolve-Path $TargetPath
    }

    if (Test-Path $JunctionPath) {
        $item = Get-Item $JunctionPath -ErrorAction SilentlyContinue
        if ($item.LinkType -eq "Junction") {
            if (-not $Force) {
                Write-OK "Junction already exists: $JunctionPath → $($item.Target)"
                return
            }
            [System.IO.Directory]::Delete($JunctionPath)
            Write-Warn "Removed existing junction: $JunctionPath"
        } else {
            Write-Warn "$JunctionPath exists but is NOT a junction. Inspect manually — skipping."
            return
        }
    }

    New-Item -ItemType Junction -Path $JunctionPath -Target $target.Path | Out-Null
    Write-OK "Created: $JunctionPath → $($target.Path)"

    # Verify round-trip
    $verify = Join-Path $target.Path ".junction-ok"
    Set-Content -Path $verify -Value "ok" -ErrorAction SilentlyContinue
    if (Test-Path (Join-Path $JunctionPath ".junction-ok")) {
        Write-OK "Round-trip verified (write on target, read via junction)"
        Remove-Item $verify -Force -ErrorAction SilentlyContinue
    } else {
        Write-Warn "Round-trip check failed — junction may not be transparent"
    }
}

# ── 1. Ensure .agents/skills/ source exists ───────────────────────────────────
Write-Step "Ensuring .agents/skills/ source directory..."
$agentsSkills = Join-Path $Root ".agents\skills"
if (-not (Test-Path $agentsSkills)) {
    New-Item -ItemType Directory -Path $agentsSkills -Force | Out-Null
    Write-OK "Created .agents/skills/"
}

# If .claude/skills is a real dir (not yet a junction), migrate content first
$claudeSkills = Join-Path $Root ".claude\skills"
if (Test-Path $claudeSkills) {
    $item = Get-Item $claudeSkills -ErrorAction SilentlyContinue
    if ($item.LinkType -ne "Junction") {
        Write-Step "Migrating existing .claude/skills/ content → .agents/skills/..."
        Get-ChildItem $claudeSkills | ForEach-Object {
            $dest = Join-Path $agentsSkills $_.Name
            if (-not (Test-Path $dest)) {
                Copy-Item -LiteralPath $_.FullName -Destination $dest -Recurse -Force
                Write-OK "Migrated: $($_.Name)"
            }
        }
        Rename-Item -LiteralPath $claudeSkills -NewName "skills.bak" -Force
        Write-Warn "Renamed .claude/skills → .claude/skills.bak (safe to delete after verification)"
    }
}

# ── 2. Create .claude/skills → .agents/skills junction ───────────────────────
Write-Step "Linking .claude/skills → .agents/skills..."
$claudeDir = Join-Path $Root ".claude"
if (-not (Test-Path $claudeDir)) { New-Item -ItemType Directory -Path $claudeDir -Force | Out-Null }
Set-Junction -JunctionPath $claudeSkills -TargetPath $agentsSkills

# ── 3. Optionally link .claude/memory → memory/ ───────────────────────────────
if ($IncludeMemory) {
    Write-Step "Linking .claude/memory → memory/..."
    $memoryTarget = Join-Path $Root "memory"
    $claudeMemory = Join-Path $claudeDir "memory"
    if (-not (Test-Path $memoryTarget)) {
        New-Item -ItemType Directory -Path $memoryTarget -Force | Out-Null
    }
    Set-Junction -JunctionPath $claudeMemory -TargetPath $memoryTarget
}

# ── 4. Update .gitignore ───────────────────────────────────────────────────────
Write-Step "Updating .gitignore..."
$gitignorePath = Join-Path $Root ".gitignore"
$needed = @(
    "",
    "# NTFS junctions (local only — source tracked via .agents/ and memory/)",
    ".claude/skills",
    ".claude/memory"
)
$existing = if (Test-Path $gitignorePath) { Get-Content $gitignorePath } else { @() }
$added = 0
foreach ($line in $needed) {
    if ($line -notin $existing) {
        Add-Content -Path $gitignorePath -Value $line
        $added++
    }
}
Write-OK "Added $added new .gitignore entries"

# ── 5. Summary ────────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Cyan
Write-Host " Brain sharing active:" -ForegroundColor Cyan
Write-Host "   Edit skills in  .agents/skills/   (committed, Codex native)" -ForegroundColor White
Write-Host "   Claude Code reads .claude/skills/ (junction → same files)"   -ForegroundColor White
if ($IncludeMemory) {
    Write-Host "   Edit memories in memory/          (committed, both agents)" -ForegroundColor White
    Write-Host "   Claude Code reads .claude/memory/ (junction → same files)" -ForegroundColor White
}
Write-Host ""
Write-Host " Any skill edit is instantly visible to both agents." -ForegroundColor Green
Write-Host "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━" -ForegroundColor Cyan
