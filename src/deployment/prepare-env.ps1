# Derive a cloud runtime secret from local settings without printing credential values.
param([string]$Output = '.local/migration/runtime.env')
$ErrorActionPreference = 'Stop'
$allowed = @(
    'DEEPSEEK_API_KEY', 'DEEPSEEK_MODEL', 'DEEPSEEK_BASE_URL',
    'DEEPSEEK_MAX_OUTPUT_TOKENS', 'DEEPSEEK_CONTEXT_WINDOW',
    'OPENAI_MODEL', 'GEMINI_MODEL', 'GEMINI_MIN_INTERVAL_SECONDS', 'JEV_MODEL',
    'LLM_PROVIDER', 'RELEVANCE_PROVIDER', 'RELEVANCE_MODEL_URL',
    'COLLECT_CATEGORIES', 'COLLECT_DATE_FROM', 'COLLECT_DATE_TO',
    'COLLECT_MAX_RESULTS', 'COLLECT_REFERENCES', 'EMBEDDER', 'CHUNK_METHOD',
    'CHUNK_SIZE', 'CHUNK_OVERLAP', 'GRAPH_EXTRACTOR', 'GRAPH_MAX_DF_RATIO',
    'GRAPH_NEIGHBORS', 'CARD_PROVIDER', 'CARD_LIMIT', 'CARD_WORKERS'
)
$lines = Get-Content -LiteralPath '.env' | Where-Object {
    $_ -match '^([A-Z0-9_]+)=' -and $Matches[1] -in $allowed
}
$content = ($lines -join "`n") + "`n"
$password = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24)).ToLowerInvariant()
$updates = [ordered]@{
    POSTGRES_PASSWORD = $password
    GCP_PROJECT = 'jovial-root-508703-n0'
    PUBLIC_API_URL = 'http://localhost:9000'
}
foreach ($name in $updates.Keys) {
    $pattern = '(?m)^' + [regex]::Escape($name) + '=.*$'
    if ([regex]::IsMatch($content, $pattern)) {
        $content = [regex]::Replace($content, $pattern, ($name + '=' + $updates[$name]))
    } else { $content += "`n$name=$($updates[$name])`n" }
}
[IO.File]::WriteAllText((Join-Path (Get-Location) $Output), $content, [Text.UTF8Encoding]::new($false))
Write-Output 'Prepared cloud environment; credential values are not displayed.'
