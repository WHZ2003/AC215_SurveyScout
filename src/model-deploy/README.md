# model-deploy

The serverless relevance-model API used by SurveyScout. It is a small FastAPI service designed
for Cloud Run: the container listens on `$PORT`, writes structured request logs to stdout, and
loads a versioned logistic-regression artifact from `MODEL_PATH`.

The checked-in `model/model.json` is a deterministic baseline so the deployment can be exercised
before the Vertex AI training workflow publishes its first artifact. MS3 training should replace
the coefficients and version while preserving the feature names and API contract.

## Local verification

```bash
cd src/model-deploy
uv sync
uv run uvicorn model_service.service:app --host 0.0.0.0 --port 8080
```

Then:

```bash
curl http://localhost:8080/health
curl -X POST http://localhost:8080/predict \
  -H "Content-Type: application/json" \
  -d '{"instances":[{"question":"How are long-context models evaluated?","subtopic":"benchmark design","paper":{"arxiv_id":"2308.14508","title":"LongBench","snippet":"A bilingual multitask benchmark for long context understanding.","year":2023,"similarity":0.82}}]}'
```

## Cloud Run

Build from this directory or deploy it with `gcloud run deploy --source`. Recommended MS3
settings are 1 CPU, 1 GiB memory, concurrency 4, timeout 120 seconds, zero minimum instances and
two maximum instances. Set `MODEL_PATH=/app/model/model.json` for the image-bundled artifact.

The serving API is intentionally separate from `api-service`. Configure the application backend
with:

```text
RELEVANCE_PROVIDER=trained
RELEVANCE_MODEL_URL=https://<cloud-run-service-url>
```

Endpoints:

- `GET /health`: readiness and active model version.
- `GET /model-info`: model version, features and decision threshold.
- `POST /predict`: one to 64 paper/subtopic instances; returns ordered probabilities.

## Deployed service and reproduction

Project: `jovial-root-508703-n0`; region: `us-central1`; service: `surveyscout-relevance`.
URL: https://surveyscout-relevance-152050839370.us-central1.run.app
The service is public as of 2026-11-12, following explicit owner approval. The service-level
IAM policy grants `roles/run.invoker` to `allUsers`; no token or API key is needed.
Open [/docs](https://surveyscout-relevance-152050839370.us-central1.run.app/docs) for interactive
API documentation or [/health](https://surveyscout-relevance-152050839370.us-central1.run.app/health)
for readiness. The root path `/` does not provide a page.

The deployed baseline revision is `surveyscout-relevance-00001-lhm`, image digest
`sha256:9f7029d1c36d5b2d1a0e940bb4322ba83d871c894ca7c716b543a90ba955bb62`.
Cloud Build `c9db46f0-b109-423e-aa97-e316046c8e63` succeeded on 2026-11-12 UTC.
Both service and revision instance maxima are 2. Minimum instances are 0; this is not a hard
billing cap. The runtime uses `surveyscout-run@jovial-root-508703-n0.iam.gserviceaccount.com`
with no project-level role bindings. No service-account key is embedded in the image.

Run these PowerShell commands from the repository root, using an installed gcloud CLI:

```powershell
gcloud auth login
gcloud config set project jovial-root-508703-n0
./src/model-deploy/deploy.ps1 -Public
Invoke-RestMethod https://surveyscout-relevance-152050839370.us-central1.run.app/health
```

The deploy script builds only `src/model-deploy`, resolves the image digest, and deploys that
immutable digest. It expects enabled Cloud Run, Cloud Build, Artifact Registry and logging APIs,
an Artifact Registry Docker repository named `surveyscout`, and the runtime service account.
Pass `-Gcloud <path-to-gcloud.cmd>` when using the local portable SDK. To deliberately permit
anonymous callers, deploy with `-Public`; this grants service-level invocation to `allUsers`.
The script defaults to private if `-Public` is omitted. Anonymous smoke tests passed for health,
prediction, OpenAPI and validation (422), and the backend adapter passed a 65-paper batch test.
Private deployment requires caller authentication and `run.routes.invoke`, for example through
`roles/run.invoker` on this service. The production backend adapter currently has no automatic
ID-token provider: use public access or add workload-identity authentication before configuring
a private service as its production URL. The test's injected authenticated client does not
constitute production authentication integration. Tests, verification scripts and their output
are retained locally and intentionally excluded from the source-only `milestone3` branch.

## Monitoring

Cloud Run captures request logs and stdout automatically. Each application log contains path,
status, latency in milliseconds, request ID and model version, but not the paper content or tokens.
5xx responses are logged at ERROR; validation failures are recorded with status 422 at INFO.

Open [Logs Explorer](https://console.cloud.google.com/logs/query?project=jovial-root-508703-n0)
and use:

```text
resource.type="cloud_run_revision"
resource.labels.service_name="surveyscout-relevance"
jsonPayload.message="model_request"
```

Add `jsonPayload.status>=400` for failures. Cloud Run's Metrics tab supplies request count,
latency, instance count, CPU and memory charts. No custom alert notification channel was configured.
Viewers need `roles/logging.viewer` to read ordinary logs; this deployment reused the operator's
existing project Owner access without creating a new viewer binding.

## MS3 scope

Deployment, API verification and basic logging are implemented. The artifact is still a manually
specified baseline, not a completed Vertex training run. `model-training` and `ml-workflow` still
need the team's reproducible training, experiment tracking and Vertex pipeline. A successful API
call does not establish model quality or complete all MS3 objectives. Capture the live smoke-test
response and training run as screenshots for the course submission once both are available.
