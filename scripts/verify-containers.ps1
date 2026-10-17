# Build every local core/check image; preserve the existing corpus and historical reviews.
param([switch]$SkipPaid)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$compose = Join-Path $repoRoot 'docker-compose.local.yml'

function Invoke-Compose {
    & docker compose -f $compose @args
    if ($LASTEXITCODE -ne 0) { throw "Compose step failed: $($args -join ' ')" }
}

& (Join-Path $PSScriptRoot 'start-local.ps1')
Invoke-Compose config --quiet
Invoke-Compose --profile pipeline --profile verify --profile checks build
$before = @(Invoke-RestMethod 'http://localhost:9000/api/v1/reviews' | Write-Output)
$beforeReports = @{}
foreach ($run in $before | Where-Object { $_.status -eq 'done' }) {
    $saved = Invoke-RestMethod "http://localhost:9000/api/v1/reviews/$($run.run_id)"
    $beforeReports[$run.run_id] = $saved.report | ConvertTo-Json -Depth 100 -Compress
}

# These are one-shot jobs, not daemons. Help validates their installed entrypoints without
# recollecting or overwriting the user's corpus. RAG exercises the existing real index below.
Invoke-Compose run --rm --no-deps data-collector help
Invoke-Compose run --rm --no-deps data-processor help
Invoke-Compose run --rm --no-deps api-tests
Invoke-Compose run --rm --no-deps repo-checks
Invoke-Compose run --rm --no-deps verify-retrieval
if (-not $SkipPaid) {
    # Three runs; each caps actual DeepSeek requests at six. No offline replacement.
    Invoke-Compose run --rm --no-deps verify-memory
}

# Restart the actual serving API as well as the private verifier's API child.
Invoke-Compose restart api-service
$ready = $false
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    try {
        $health = Invoke-RestMethod 'http://localhost:9000/health'
        if ($health.status -eq 'ok') { $ready = $true; break }
    } catch { }
    Start-Sleep -Seconds 2
}
if (-not $ready) { throw 'Serving API did not recover after container restart.' }
foreach ($run in $before) {
    $restored = Invoke-RestMethod "http://localhost:9000/api/v1/reviews/$($run.run_id)"
    if ($restored.run_id -ne $run.run_id) { throw 'Historical run missing after restart.' }
    if ($beforeReports.ContainsKey($run.run_id) -and
        ($restored.report | ConvertTo-Json -Depth 100 -Compress) -ne $beforeReports[$run.run_id]) {
        throw 'A completed historical report changed after restart.'
    }
}
$result = @{
    provider = $health.providers
    historicalRunsPreserved = $before.Count
    servingApiRestart = 'passed'
    paidVerification = $(if ($SkipPaid) { 'skipped' } else { 'passed' })
    containers = (& docker compose -f $compose ps --format json | ConvertFrom-Json)
}
$result | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (
    Join-Path $repoRoot 'docs/evidence/container_stack_verification.json'
) -Encoding utf8
Write-Output 'Container verification passed. Application: http://localhost:3000'
