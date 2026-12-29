# One-command deploy for Students Journal OCR on Windows (PowerShell).
# ASCII-only on purpose: Windows PowerShell 5.1 reads BOM-less scripts as ANSI.
#
#   .\scripts\deploy.ps1                 # git pull + DB backup + build + start + healthcheck
#   .\scripts\deploy.ps1 -NoPull         # skip git update
#   .\scripts\deploy.ps1 -NoBuild        # skip image rebuild
#   .\scripts\deploy.ps1 -NoBackup       # skip SQLite backup before deploy
#   .\scripts\deploy.ps1 -Branch main    # checkout branch and update it
#   .\scripts\deploy.ps1 -Down           # stop and remove containers (volumes kept)
#
# The script checks Docker, creates .env from .env.example, verifies a clean git
# tree and does a fast-forward git pull, takes a consistent SQLite backup from
# the running container, builds the image (installs Python deps), starts
# containers, runs Alembic migrations inside the entrypoint and waits for
# /api/health to return 200.

param(
    [switch]$NoPull,
    [switch]$NoBuild,
    [switch]$NoBackup,
    [switch]$Down,
    [string]$Branch
)

$ErrorActionPreference = "Stop"

function Fail([string]$msg) {
    Write-Host $msg -ForegroundColor Red
    exit 1
}

function Get-EnvValue([string]$key) {
    $value = $null
    if (Test-Path ".env") {
        foreach ($line in Get-Content ".env") {
            if ($line -match "^$([regex]::Escape($key))=(.*)$") {
                $value = $Matches[1].Trim()
            }
        }
    }
    return $value
}

function Invoke-SqliteBackup {
    $cid = (& docker compose ps -q app | Select-Object -First 1)
    if (-not $cid) {
        Write-Host "==> DB backup: skipped (app container is not started yet)"
        return
    }
    $running = (& docker inspect -f '{{.State.Running}}' $cid).Trim()
    if ($LASTEXITCODE -ne 0 -or $running -ne "true") {
        Write-Host "==> DB backup: skipped (app container is not running)"
        return
    }

    Write-Host "==> Backing up SQLite from the running container"
    $py = @'
import os
import sqlite3
import sys

src_path = "/app/data/students_rating.sqlite3"
if not os.path.exists(src_path):
    sys.exit(3)
tmp = "/app/data/.deploy-backup.sqlite3"
if os.path.exists(tmp):
    os.remove(tmp)
src = sqlite3.connect(src_path)
dst = sqlite3.connect(tmp)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
'@
    $py | docker compose exec -T app python -
    $status = $LASTEXITCODE
    if ($status -eq 3) {
        Write-Host "    DB not created yet - skipped"
        return
    }
    if ($status -ne 0) {
        Fail "SQLite backup failed (exit code $status) - deploy aborted."
    }

    New-Item -ItemType Directory -Force -Path "backups" | Out-Null
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $dest = "backups/deploy-$stamp.sqlite3"
    docker compose cp "app:/app/data/.deploy-backup.sqlite3" $dest
    if ($LASTEXITCODE -ne 0) { Fail "Copying SQLite backup failed." }
    docker compose exec -T app rm -f /app/data/.deploy-backup.sqlite3 | Out-Null
    Write-Host "    Saved: $dest"

    # Keep the last 5 backups
    Get-ChildItem "backups/deploy-*.sqlite3" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 5 |
        Remove-Item -Force
}

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Fail "Docker not found. Install Docker Desktop and run this script again."
}
docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Fail "Docker daemon is not running. Start Docker Desktop and try again."
}
docker compose version *> $null
if ($LASTEXITCODE -ne 0) {
    Fail "docker compose (v2 plugin) not found."
}

if ($Down) {
    docker compose down
    Write-Host "Stack stopped. Data stays in volume students-rating_app_data."
    exit 0
}

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example (fill OPENAI_API_KEY and optional second provider)"
}

$appPort = Get-EnvValue "APP_PORT"
if (-not $appPort) { $appPort = "8000" }

$beforeRev = $null
if (-not $NoPull) {
    if ((Test-Path ".git") -and (Get-Command git -ErrorAction SilentlyContinue)) {
        $dirty = @(git status --porcelain --untracked-files=no | Where-Object { $_ })
        if ($LASTEXITCODE -ne 0) { Fail "git status failed." }
        if ($dirty.Count -gt 0) {
            Write-Host "Working tree has uncommitted changes:"
            $dirty | ForEach-Object { Write-Host "  $_" }
            Fail "Commit/revert them or run with -NoPull."
        }
        $currentBranch = (git rev-parse --abbrev-ref HEAD).Trim()
        if ($LASTEXITCODE -ne 0) { Fail "Cannot determine current git branch." }
        $targetBranch = if ($Branch) { $Branch } else { $currentBranch }
        if ($targetBranch -eq "HEAD") {
            Fail "Detached HEAD detected. Specify -Branch <name> or use -NoPull."
        }
        Write-Host "==> Updating code: git pull --ff-only origin $targetBranch"
        $beforeRev = (git rev-parse --short HEAD).Trim()
        git fetch origin $targetBranch
        if ($LASTEXITCODE -ne 0) { Fail "git fetch failed." }
        if ($targetBranch -ne $currentBranch) {
            Write-Host "==> Checking out branch $targetBranch"
            git show-ref --verify --quiet "refs/heads/$targetBranch"
            if ($LASTEXITCODE -eq 0) {
                git checkout $targetBranch
            } else {
                git checkout -b $targetBranch --track "origin/$targetBranch"
            }
            if ($LASTEXITCODE -ne 0) { Fail "git checkout failed." }
        }
        git pull --ff-only origin $targetBranch
        if ($LASTEXITCODE -ne 0) { Fail "git pull failed (non-fast-forward or conflicts)." }
        $afterRev = (git rev-parse --short HEAD).Trim()
        if ($beforeRev -eq $afterRev) {
            Write-Host "    Code is up to date ($afterRev)"
        } else {
            Write-Host "    Updated: $beforeRev -> $afterRev"
        }
    } else {
        Write-Host "==> Git repository not found - skipping git pull"
    }
}

if (-not $NoBackup) {
    $externalDb = Get-EnvValue "APP_DATABASE_URL"
    if ($externalDb) {
        Write-Host "==> DB backup: skipped (external DB configured in APP_DATABASE_URL)"
    } else {
        Invoke-SqliteBackup
    }
}

if (-not $NoBuild) {
    Write-Host "==> Building image (first run takes ~1-2 min)"
    docker compose build
    if ($LASTEXITCODE -ne 0) { Fail "Image build failed." }
}

Write-Host "==> Starting containers (entrypoint applies Alembic migrations)"
docker compose up -d --remove-orphans
if ($LASTEXITCODE -ne 0) { Fail "docker compose up failed." }

Write-Host "==> Waiting for http://localhost:$appPort/api/health"
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $resp = Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:$appPort/api/health" -TimeoutSec 3
        if ($resp.StatusCode -eq 200) { $ready = $true; break }
    } catch {
    }
    Start-Sleep -Seconds 2
}
if (-not $ready) {
    docker compose logs app --tail 40
    if ($beforeRev) {
        $currentRev = (git rev-parse --short HEAD).Trim()
        if ($currentRev -ne $beforeRev) {
            Write-Host "To roll back: git reset --hard $beforeRev; .\scripts\deploy.ps1 -NoPull" -ForegroundColor Yellow
        }
    }
    Fail "Application did not respond within 120s."
}

Write-Host ""
Write-Host "Ready: http://localhost:$appPort" -ForegroundColor Green
if ($beforeRev) {
    $currentRev = (git rev-parse --short HEAD).Trim()
    Write-Host "Revision: $currentRev (was $beforeRev)"
}
Write-Host "Check OCR readiness in the environment bar (button 'Proverit provayderov')."
Write-Host "Useful commands:"
Write-Host "  docker compose ps"
Write-Host "  docker compose logs -f app"
Write-Host "  .\scripts\deploy.ps1 -Down"
