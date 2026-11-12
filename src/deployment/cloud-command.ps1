param(
    [Parameter(Mandatory = $true)][string]$Command,
    [string]$Gcloud = 'gcloud',
    [string]$SshKey = "$PSScriptRoot/../../.local/migration/google_compute_engine"
)
& $Gcloud compute ssh surveyscout@surveyscout-app --project=jovial-root-508703-n0 `
    --zone=us-central1-a --tunnel-through-iap --ssh-key-file=$SshKey `
    --ssh-flag=-batch --ssh-flag=-hostkey `
    --ssh-flag='SHA256:qLMqY9v3RVfN0rMWJSdcAIAQmk2hV/vQUkFd8g/JATo' `
    --command=$Command --quiet
if ($LASTEXITCODE -ne 0) { throw "Remote command failed: $LASTEXITCODE" }
