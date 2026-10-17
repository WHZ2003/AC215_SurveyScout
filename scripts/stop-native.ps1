# One-time migration helper: stop only the previously recorded native SurveyScout processes.
$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$pidFile = Join-Path $repoRoot '.local/services.json'
if (Test-Path -LiteralPath $pidFile) {
    foreach ($entry in (Get-Content -LiteralPath $pidFile -Raw | ConvertFrom-Json)) {
        $process = Get-Process -Id $entry.id -ErrorAction SilentlyContinue
        if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $entry.started) {
            # Next dev owns a child listener; stop only the verified project child.
            $children = @()
            if ($entry.name -eq 'frontend') {
                $serverPath = Join-Path $repoRoot 'src\frontend-app\node_modules\next\dist\server\lib\start-server.js'
                $children = @(Get-CimInstance Win32_Process | Where-Object {
                    $_.ParentProcessId -eq $entry.id -and
                    $_.ExecutablePath -eq $process.Path -and
                    $_.CommandLine -and $_.CommandLine.Contains($serverPath)
                })
            }
            Stop-Process -Id $entry.id
            foreach ($child in $children) {
                Stop-Process -Id $child.ProcessId -ErrorAction SilentlyContinue
            }
        }
    }
    Remove-Item -LiteralPath $pidFile
}
Write-Output 'Stopped the recorded local SurveyScout services.'
