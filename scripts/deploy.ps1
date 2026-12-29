# One-command deploy for Students Journal OCR on Windows (PowerShell).
# ASCII-only on purpose: Windows PowerShell 5.1 reads BOM-less scripts as ANSI.
#
#   .\scripts\deploy.ps1            # app on SQLite (OCR backend from .env)
#   .\scripts\deploy.ps1 -NoBuild   # skip image rebuild
#   .\scripts\deploy.ps1 -Down      # stop and remove containers (volumes kept)
#
# The script checks Docker, creates .env from .env.example, builds the image
# (installs Python deps), starts containers, runs Alembic migrations inside the
# entrypoint and waits for /api/health to return 200.

param(
    [switch]$NoBuild,
    [switch]$Down
)

$ErrorActionPreference = "Stop"

function Fail([string]$msg) {
    Write-Host $msg -ForegroundColor Red
    exit 1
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

$appPort = "8000"
foreach ($line in Get-Content ".env") {
    if ($line -match "^APP_PORT=(.+)$") { $appPort = $Matches[1].Trim() }
}

if (-not $NoBuild) {
    Write-Host "==> Building image (first run takes ~1-2 min)"
    docker compose build
    if ($LASTEXITCODE -ne 0) { Fail "Image build failed." }
}

Write-Host "==> Starting containers"
docker compose up -d
if ($LASTEXITCODE -ne 0) { Fail "docker compose up failed." }

Write-Host "==> Waiting for http://localhost:$appPort/api/health"
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $resp = Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:$appPort/api/health" -TimeoutSec 3
        if ($resp.StatusCode -eq 200) { $ready = $true; break }
    } catch {
        Start-Sleep -Seconds 2
    }
}
if (-not $ready) {
    docker compose logs app --tail 40
    Fail "Application did not respond within 120s."
}

Write-Host ""
Write-Host "Ready: http://localhost:$appPort" -ForegroundColor Green
Write-Host "Check OCR readiness in the environment bar (button 'Proverit provayderov')."
Write-Host "Useful commands:"
Write-Host "  docker compose ps"
Write-Host "  docker compose logs -f app"
Write-Host "  .\scripts\deploy.ps1 -Down"
