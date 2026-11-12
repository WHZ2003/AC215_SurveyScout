# Keep this command running while browsing localhost. No application ports are public.
param([string]$Gcloud = 'gcloud')
$key = Join-Path $PSScriptRoot '../../.local/migration/google_compute_engine'

# Avoid reporting success from an unrelated app or an older tunnel.
$listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
foreach ($port in @(3000, 9000)) {
    if ($listeners | Where-Object { $_.Port -eq $port }) {
        throw "Local port $port is already in use. If an earlier tunnel is running, press Ctrl+C in that terminal first, then retry."
    }
}

Write-Host 'Connecting to SurveyScout on GCP; checking the app and API...'
Write-Host 'Keep this terminal open. Press Ctrl+C to disconnect.'

# SSH stays in the foreground so its errors and Ctrl+C behavior are preserved.
# A separate runspace checks readiness and writes directly to the same terminal.
$readiness = [PowerShell]::Create()
[void]$readiness.AddScript({
    $deadline = [DateTime]::UtcNow.AddSeconds(120)
    while ([DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Seconds 2
        try {
            $health = Invoke-WebRequest -Uri 'http://127.0.0.1:9000/health' -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
            $app = Invoke-WebRequest -Uri 'http://127.0.0.1:3000' -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
            if ($health.StatusCode -eq 200 -and ($health.Content | ConvertFrom-Json).status -eq 'ok' -and $app.StatusCode -eq 200) {
                [Console]::WriteLine("`n[CONNECTED] SurveyScout app and API are reachable.")
                [Console]::WriteLine('  App:        http://localhost:3000')
                [Console]::WriteLine('  API docs:   http://localhost:9000/docs')
                [Console]::WriteLine('  API health: http://localhost:9000/health')
                [Console]::WriteLine('Open these URLs in your browser. Keep this terminal open; Ctrl+C disconnects.')
                return
            }
        }
        catch {
            # The SSH tunnel or application may still be starting.
        }
    }
    [Console]::WriteLine("`n[WAITING] The app and API did not both become ready within 120 seconds.")
    [Console]::WriteLine('Check the SSH messages above. The SSH command is still running; no success has been confirmed.')
})

try {
    $readinessTask = $readiness.BeginInvoke()
    & $Gcloud compute ssh surveyscout@surveyscout-app --project=jovial-root-508703-n0 `
    --zone=us-central1-a --tunnel-through-iap --ssh-key-file=$key `
    --ssh-flag=-batch --ssh-flag=-hostkey `
    --ssh-flag='SHA256:qLMqY9v3RVfN0rMWJSdcAIAQmk2hV/vQUkFd8g/JATo' `
    --ssh-flag=-L --ssh-flag=3000:localhost:3000 `
    --ssh-flag=-L --ssh-flag=9000:localhost:9000 --command='sleep infinity' --quiet
    if ($LASTEXITCODE -ne 0) { throw "Tunnel exited: $LASTEXITCODE" }
}
finally {
    $readiness.Stop()
    $readiness.Dispose()
    Write-Host 'Connection command ended.'
}
