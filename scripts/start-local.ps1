param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$composeFile = Join-Path $repoRoot 'docker-compose.local.yml'
# The current terminal may predate installation and not yet have Docker on PATH.
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    foreach ($bin in @(
        (Join-Path $env:LOCALAPPDATA 'Programs/DockerDesktop/resources/bin'),
        (Join-Path $env:ProgramFiles 'Docker/Docker/resources/bin')
    )) {
        if (Test-Path -LiteralPath (Join-Path $bin 'docker.exe')) {
            $env:PATH = "$bin;$env:PATH"
            break
        }
    }
}
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw 'Docker Desktop with Linux containers and Compose v2 is required. No native fallback is allowed.'
}
$engineOS = & docker info --format '{{.OSType}}'
if ($LASTEXITCODE -ne 0) { throw 'Docker Engine is unavailable. Start Docker Desktop first.' }
if ($engineOS -ne 'linux') { throw 'Switch Docker Desktop to Linux containers.' }
& docker compose version --short | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Docker Compose v2 is required.' }
if ($Stop) {
    & docker compose -f $composeFile down
    if ($LASTEXITCODE -ne 0) { throw 'Compose stop failed.' }
    exit
}
if (-not (Test-Path -LiteralPath (Join-Path $repoRoot 'data/processed/index.json'))) {
    throw 'Build the library with the container pipeline first; see docs/local_run.md.'
}
# Preflight succeeded; migrate the owned native listeners, preserving all data.
& (Join-Path $PSScriptRoot 'stop-native.ps1')
& docker compose -f $composeFile up --build --detach --wait
if ($LASTEXITCODE -ne 0) { throw 'Container startup failed. Inspect docker compose logs.' }
Write-Output 'Containerized SurveyScout: http://localhost:3000 ; API: http://localhost:9000/docs'
