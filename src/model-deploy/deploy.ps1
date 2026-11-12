param(
    [string]$Project = 'jovial-root-508703-n0',
    [string]$Region = 'us-central1',
    [string]$Service = 'surveyscout-relevance',
    [string]$Tag = ('release-' + (Get-Date -Format 'yyyyMMdd-HHmmss')),
    [string]$Gcloud = 'gcloud',
    [switch]$Public
)
$ErrorActionPreference = 'Stop'
function Invoke-Gcloud {
    & $Gcloud @args
    if ($LASTEXITCODE -ne 0) { throw "gcloud failed with exit code $LASTEXITCODE" }
}

# Prerequisites: enabled APIs, Artifact Registry repository 'surveyscout', runtime SA.
# Build only this directory: never upload the root .env, data, or local credentials.
$image = "$Region-docker.pkg.dev/$Project/surveyscout/relevance-api:$Tag"
Invoke-Gcloud builds submit $PSScriptRoot --project=$Project --tag=$image --quiet
$imageInfo = Invoke-Gcloud artifacts docker images describe $image --project=$Project --format=json
$digest = ($imageInfo | ConvertFrom-Json).image_summary.digest
if (-not $digest) { throw 'Cannot resolve immutable image digest' }
$immutableImage = "$Region-docker.pkg.dev/$Project/surveyscout/relevance-api@$digest"
$access = if ($Public) { '--allow-unauthenticated' } else { '--no-allow-unauthenticated' }
Invoke-Gcloud run deploy $Service --project=$Project --region=$Region --platform=managed `
    --image=$immutableImage --service-account="surveyscout-run@$Project.iam.gserviceaccount.com" `
    --cpu=1 --memory=1Gi --concurrency=4 --timeout=120 --port=8080 `
    --min=0 --max=2 --min-instances=0 --max-instances=2 $access --quiet
Invoke-Gcloud run services describe $Service --project=$Project --region=$Region --format='value(status.url)'
