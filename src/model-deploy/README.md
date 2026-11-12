# model-deploy

The serverless relevance-model API of SurveyScout: a small FastAPI service on **Cloud Run** that
returns, for a paper and a subtopic, the probability that the paper is relevant. The container
listens on `$PORT`, writes structured request logs to stdout, and loads a versioned
logistic-regression artifact from `MODEL_PATH`.

**The model it serves is a manually specified baseline.** The coefficients in
[`model/model.json`](model/model.json) (`baseline-20261111-v1`) were set by hand; no training run
produced them. The model that MS3 trains, the paper-card writer in
[model-training](../model-training/README.md), is a different model for a different task; it is
served by the [card-service](../card-service/README.md), not by this API.

| Endpoint | What it returns |
|---|---|
| `GET /health` | readiness and the active model version |
| `GET /model-info` | model version, features and decision threshold |
| `POST /predict` | probabilities for one to 64 paper/subtopic instances, in the same order |
| `GET /docs` | interactive API documentation (OpenAPI) |

## Run locally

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

## The deployed service

| | |
|---|---|
| Project, region, service | `jovial-root-508703-n0`, `us-central1`, `surveyscout-relevance` |
| URL | https://surveyscout-relevance-152050839370.us-central1.run.app |
| API documentation | [/docs](https://surveyscout-relevance-152050839370.us-central1.run.app/docs); readiness at [/health](https://surveyscout-relevance-152050839370.us-central1.run.app/health). The root path `/` does not provide a page. |
| Access | public as of 2026-11-12, following explicit owner approval: the service-level IAM policy grants `roles/run.invoker` to `allUsers`, so no token or API key is needed |
| Revision | `surveyscout-relevance-00001-lhm`, image digest `sha256:9f7029d1c36d5b2d1a0e940bb4322ba83d871c894ca7c716b543a90ba955bb62` |
| Build | Cloud Build `c9db46f0-b109-423e-aa97-e316046c8e63`, succeeded on 2026-11-12 UTC |
| Scaling | 1 CPU, 1 GiB memory, concurrency 4, timeout 120 seconds; minimum instances 0, maximum 2 for the service and the revision. This is not a hard billing cap. |
| Runs as | `surveyscout-run@jovial-root-508703-n0.iam.gserviceaccount.com`, with no project-level role bindings. No service-account key is embedded in the image. |

The deployed service answering `curl` on 2026-11-12:

<img src="../../docs/images/ms3_cloud_run_curl.png" alt="curl of /health on the deployed Cloud Run service returns status ok and the model version" width="720">

## Deploy

Run these PowerShell commands from the repository root, using an installed gcloud CLI:

```powershell
gcloud auth login
gcloud config set project jovial-root-508703-n0
./src/model-deploy/deploy.ps1 -Public
Invoke-RestMethod https://surveyscout-relevance-152050839370.us-central1.run.app/health
```

The deploy script builds only `src/model-deploy`, resolves the image digest, and deploys that
immutable digest. The image sets `MODEL_PATH=/app/model/model.json`, the artifact bundled in it.
The script expects enabled Cloud Run, Cloud Build, Artifact Registry and logging APIs, an
Artifact Registry Docker repository named `surveyscout`, and the runtime service account. Pass
`-Gcloud <path-to-gcloud.cmd>` when using the local portable SDK.

Access is private unless `-Public` is given: `-Public` grants service-level invocation to
`allUsers`. A private deployment requires caller authentication and `run.routes.invoke`, for
example through `roles/run.invoker` on this service.

## Use from the application backend

The serving API is intentionally separate from `api-service`. The backend selects it with:

```text
RELEVANCE_PROVIDER=trained
RELEVANCE_MODEL_URL=https://<cloud-run-service-url>
```

The backend adapter currently has no automatic ID-token provider: use public access, or add
workload-identity authentication before configuring a private service as its production URL.

## Logs and monitoring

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

## Verification

Anonymous smoke tests passed for health, prediction, OpenAPI and validation (422), and the backend
adapter passed a 65-paper batch test. The test's injected authenticated client does not constitute
production authentication integration. Tests, verification scripts and their output are retained
locally and intentionally excluded from the source-only `milestone3` branch.

## Status and limits

- Implemented: the deployment on Cloud Run, the documented API, request logging in Cloud Logging.
- The artifact is a manually specified baseline, not the output of a training run. A successful
  API call does not establish model quality.
- The team's training, experiment tracking and Vertex AI pipeline are implemented for another
  model, the card writer ([model-training](../model-training/README.md),
  [ml-workflow](../ml-workflow/README.md)). That model is served by a second Cloud Run service,
  the [card-service](../card-service/README.md), in the project `surveyscout-ac215`.
- Planned: a relevance artifact produced by a training run, published with a new version while
  keeping the feature names and the API contract.
