param([switch]$Stop)
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$runtimeDir = Join-Path $repoRoot '.local'
$pidFile = Join-Path $runtimeDir 'services.json'
$pythonExe = Join-Path $runtimeDir 'venv/Scripts/python.exe'
$nodeExe = (Get-Command node.exe).Source

if ($Stop) {
    if (Test-Path -LiteralPath $pidFile) {
        foreach ($entry in (Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json)) {
            $process = Get-Process -Id $entry.id -ErrorAction SilentlyContinue
            if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $entry.started) {
                Stop-Process -Id $entry.id
            }
        }
        Remove-Item -LiteralPath $pidFile
    }
    Write-Output 'Stopped the recorded local SurveyScout services.'
    exit
}

foreach ($port in @(3000, 8080, 9000)) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        throw "Port $port is occupied. Stop the existing service before starting another copy."
    }
}
if (-not (Test-Path (Join-Path $repoRoot 'data/processed/index.json'))) {
    throw 'Build the library first: python scripts/local_runtime.py processor all'
}
$env:PYTHONUTF8 = '1'
$env:NEXT_PUBLIC_API_URL = 'http://localhost:9000'
$env:NEXT_TELEMETRY_DISABLED = '1'
$services = @(
    @{ name='mcp'; exe=$pythonExe; arguments=@('scripts/local_runtime.py', 'mcp'); cwd=$repoRoot },
    @{ name='api'; exe=$pythonExe; arguments=@('scripts/local_runtime.py', 'api'); cwd=$repoRoot },
    @{ name='frontend'; exe=$nodeExe; arguments=@('node_modules/next/dist/bin/next', 'dev', '-H', '127.0.0.1', '-p', '3000'); cwd=(Join-Path $repoRoot 'src/frontend-app') }
)
$entries = @()
foreach ($service in $services) {
    $process = Start-Process -FilePath $service.exe -ArgumentList $service.arguments `
        -WorkingDirectory $service.cwd -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $runtimeDir "$($service.name).out.log") `
        -RedirectStandardError (Join-Path $runtimeDir "$($service.name).err.log")
    $entries += @{ name=$service.name; id=$process.Id; started=$process.StartTime.ToUniversalTime().Ticks.ToString() }
    $entries | ConvertTo-Json -AsArray | Set-Content -LiteralPath $pidFile
}
Write-Output 'Started local services. App: http://localhost:3000 ; API: http://localhost:9000/docs'
Write-Output 'MCP: http://localhost:8080/mcp ; logs: .local/*.log'
