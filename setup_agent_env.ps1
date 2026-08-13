param([switch]$Force, [switch]$SkipGC)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
. "$Root\scripts\enable_utf8.ps1"
Set-Location $Root

function Write-Step([string]$Msg) { Write-Host "`n[setup] $Msg" -ForegroundColor Cyan }
function Write-OK([string]$Msg)   { Write-Host "  OK  $Msg" -ForegroundColor Green }
function Write-Warn([string]$Msg) { Write-Host "  !! $Msg" -ForegroundColor Yellow }
function Write-Fail([string]$Msg) { Write-Host "  XX $Msg" -ForegroundColor Red }

# -- 1. Prerequisites ---------------------------------------------------------
Write-Step "Checking prerequisites..."
$required = @("python", "playwright-cli", "bash", "git")
foreach ($tool in $required) {
    if (Get-Command $tool -ErrorAction SilentlyContinue) {
        Write-OK "$tool found"
    } else {
        Write-Warn "$tool NOT found on PATH"
    }
}

# -- 2. Git core.symlinks check -----------------------------------------------
Write-Step "Checking Git configuration..."
$symlinks = git config --get core.symlinks 2>$null
if ($symlinks -eq "true") {
    Write-OK "core.symlinks = true"
} else {
    Write-Warn "core.symlinks = false or unset -- using NTFS junctions instead (safe, no admin needed)"
}

# -- 3. Create .agents/skills/ as canonical source ----------------------------
Write-Step "Setting up .agents/skills/ (canonical source for Codex)..."
$agentsSkillsDir = Join-Path $Root ".agents\skills"
if (-not (Test-Path $agentsSkillsDir)) {
    New-Item -ItemType Directory -Path $agentsSkillsDir -Force | Out-Null
    Write-OK "Created .agents/skills/"
} else {
    Write-OK ".agents/skills/ already exists"
}

# If .claude/skills is a real directory (not a junction yet), migrate content
$claudeSkillsReal = Join-Path $Root ".claude\skills"
if (Test-Path $claudeSkillsReal) {
    $existing = Get-Item $claudeSkillsReal -ErrorAction SilentlyContinue
    if ($existing.LinkType -ne "Junction") {
        Write-Step "Migrating .claude/skills/ content to .agents/skills/ (one-time)..."
        $items = Get-ChildItem $claudeSkillsReal -ErrorAction SilentlyContinue
        foreach ($item in $items) {
            $dest = Join-Path $agentsSkillsDir $item.Name
            if (-not (Test-Path $dest)) {
                Copy-Item -LiteralPath $item.FullName -Destination $dest -Recurse -Force
                Write-OK "Migrated $($item.Name)"
            }
        }
        Rename-Item -LiteralPath $claudeSkillsReal -NewName "skills.bak" -ErrorAction SilentlyContinue
        Write-Warn "Renamed .claude/skills to .claude/skills.bak (safe to delete after verification)"
    }
}

# -- 4. Create NTFS junction .claude/skills -> .agents/skills -----------------
Write-Step "Creating NTFS junction .claude/skills -> .agents/skills..."
$claudeDir = Join-Path $Root ".claude"
if (-not (Test-Path $claudeDir)) {
    New-Item -ItemType Directory -Path $claudeDir -Force | Out-Null
}

$junctionPath = Join-Path $claudeDir "skills"
$junctionTarget = $agentsSkillsDir

$needsCreate = $Force
if (Test-Path $junctionPath) {
    $existingItem = Get-Item $junctionPath -ErrorAction SilentlyContinue
    if ($existingItem.LinkType -eq "Junction") {
        if (-not $Force) {
            Write-OK "Junction already correct: .claude/skills -> $junctionTarget"
        } else {
            [System.IO.Directory]::Delete($junctionPath)
            $needsCreate = $true
        }
    } else {
        Write-Warn ".claude/skills exists but is not a junction -- inspect manually"
        $needsCreate = $false
    }
} else {
    $needsCreate = $true
}

if ($needsCreate) {
    New-Item -ItemType Junction -Path $junctionPath -Target $junctionTarget | Out-Null
    Write-OK "Junction created: .claude/skills -> .agents/skills"
}

# Verify junction works
$testFile = Join-Path $agentsSkillsDir ".junction-verify"
Set-Content -Path $testFile -Value "ok" -Encoding UTF8 -ErrorAction SilentlyContinue
if (Test-Path (Join-Path $junctionPath ".junction-verify")) {
    Write-OK "Junction verified (read-through works)"
    Remove-Item $testFile -Force -ErrorAction SilentlyContinue
} else {
    Write-Fail "Junction verification failed"
}

# -- 5. Update .gitignore ------------------------------------------------------
Write-Step "Updating .gitignore..."
$gitignorePath = Join-Path $Root ".gitignore"
$entries = @(
    "# NTFS junction -- do not commit (source is .agents/skills/)",
    ".claude/skills",
    "# Agent state files",
    ".apply-state/",
    "gc_browsers.ps1.log"
)

$existingLines = if (Test-Path $gitignorePath) { Get-Content $gitignorePath -Encoding UTF8 } else { @() }
$added = 0
foreach ($entry in $entries) {
    if ($existingLines -notcontains $entry) {
        Add-Content -Path $gitignorePath -Value $entry -Encoding UTF8
        $added++
    }
}
if ($added -gt 0) {
    Write-OK "Added $added entries to .gitignore"
} else {
    Write-OK ".gitignore already up to date"
}

# -- 6. Create runtime directories --------------------------------------------
Write-Step "Creating runtime directories..."
foreach ($dir in @(".apply-locks", ".apply-state")) {
    $dirPath = Join-Path $Root $dir
    if (-not (Test-Path $dirPath)) {
        New-Item -ItemType Directory -Path $dirPath -Force | Out-Null
        Write-OK "Created $dir/"
    } else {
        Write-OK "$dir/ exists"
    }
}

# -- 7. Run browser GC --------------------------------------------------------
if (-not $SkipGC) {
    $gcScript = Join-Path $Root "gc_browsers.ps1"
    if (Test-Path $gcScript) {
        Write-Step "Running browser garbage collector..."
        & $gcScript
    }
}

# -- 8. Summary ---------------------------------------------------------------
Write-Host ""
Write-Host "================================================" -ForegroundColor Cyan
Write-Host " Setup complete." -ForegroundColor Cyan
Write-Host "   .agents/skills/  <- canonical (committed to Git)" -ForegroundColor White
Write-Host "   .claude/skills/  <- NTFS junction -> .agents/skills/" -ForegroundColor White
Write-Host "   .apply-locks/    <- offer locks (local)" -ForegroundColor White
Write-Host "   .apply-state/    <- session handoff (local)" -ForegroundColor White
Write-Host ""
Write-Host " Next: .\start_agent.ps1 claude" -ForegroundColor Green
Write-Host "================================================" -ForegroundColor Cyan
