# card-service

The card API of SurveyScout: a small FastAPI service on **Cloud Run** that takes the title and the
abstract of a paper and returns its five-sentence card. **The card is written by the Gemini model
that [model-training](../model-training/README.md) tuned** and that the
[Vertex AI pipeline](../ml-workflow/README.md) registered, so this service is the deployment end
of the MS3 loop: data, training job, evaluation, deployed API.

The container holds no model. Each request is forwarded to the tuned model's endpoint on Vertex
AI, and the answer is checked (valid JSON, five fields, none empty) before it is returned.

```text
client --HTTPS + identity token--> Cloud Run: surveyscout-cards --service account--> Vertex AI endpoint
                                   (FastAPI, checks the card)                        (tuned gemini-3.5-flash-lite)
```

| Endpoint | What it returns |
|---|---|
| `GET /health` | readiness and the model version; does not call the model |
| `GET /model-info` | the model version, the Vertex AI endpoint that answers, the card fields |
| `POST /card` | the card of one paper, the model version and the tokens the call used |
| `GET /docs` | interactive API documentation (OpenAPI) |

`POST /card` takes `title` and `abstract` (required) and `arxiv_id` (optional, echoed back). It
answers 422 when a field is missing or empty, and 502 when the model call fails or the model's
answer is not a complete card.

## The request is the one the model was trained on

`card_service/writer.py` builds the request from the shared package, the same way
`trainer/models.py` does for the evaluation: the system instruction `CARD_INSTRUCTIONS`, the input
`Title: ... Abstract: ...` (`card_text`), a JSON answer constrained to the `CardDraft` schema,
minimal thinking, and the same completeness check (`is_complete`). Training and serving therefore
cannot drift apart: both import one definition from `surveyscout_common.cards`.

## The deployed service

| | |
|---|---|
| Project, region, service | `surveyscout-ac215`, `us-central1`, `surveyscout-cards` |
| URL | https://surveyscout-cards-699068972939.us-central1.run.app |
| Access | private: Cloud Run answers only callers that hold `roles/run.invoker` and send an identity token. A call without a token gets 403 from Cloud Run before it reaches the container. |
| Model | `gemini-3.5-flash-lite-cards-e3-r8`, the model tuned by the [recorded pipeline run](../ml-workflow/README.md#a-recorded-run): endpoint `projects/699068972939/locations/us/endpoints/2239731574058778624` |
| Revision | `surveyscout-cards-00001-jc8`, image digest `sha256:b387e4a56925be5b1e8b2b2daaf700679b774bd947289342fdb898e6977607ff` |
| Build | on a laptop with `docker buildx --platform linux/amd64`, pushed to Artifact Registry (`surveyscout/card-service`) |
| Scaling | 1 CPU, 512 MiB memory, concurrency 8, timeout 120 seconds; minimum instances 0, maximum 1. With no traffic there is no instance and no cost. |
| Runs as | `surveyscout-cards@surveyscout-ac215.iam.gserviceaccount.com`, whose only role is Vertex AI User. No key is in the image or in an environment variable. |

Call it from the repository root with your own Google identity (the token is passed to `curl`
and never printed; [`example.json`](example.json) holds one paper):

```bash
URL=https://surveyscout-cards-699068972939.us-central1.run.app
TOKEN=$(gcloud auth print-identity-token)

curl -s -H "Authorization: Bearer $TOKEN" $URL/health

curl -s -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d @src/card-service/example.json $URL/card
```

The deployed service answering `curl` on 2026-11-12. In the screenshot `$U` is the URL above,
`$H` is the `Authorization` header with the identity token and `$J` is `src/card-service/example.json`:

<img src="../../docs/images/ms3_card_service_curl.png" alt="curl of POST /card on the deployed Cloud Run service returns the card written by the tuned model, its version and the token counts" width="720">

The same answers as text, from an earlier call (the second one took 2.6 seconds):

```json
{"status":"ok","model_version":"gemini-3.5-flash-lite-cards-e3-r8"}
```

```json
{
  "arxiv_id": "1706.03762",
  "card": {
    "contribution": "The paper introduces the Transformer, a novel sequence transduction architecture based entirely on attention.",
    "method": "It relies solely on attention mechanisms, completely dispensing with recurrence and convolution.",
    "setting": "The model is evaluated on WMT 2014 English-to-German and English-to-French translation, as well as English constituency parsing.",
    "key_result": "It achieves 28.4 BLEU on English-to-German, sets a single-model state-of-the-art of 41.8 BLEU on English-to-French, and generalizes to English constituency parsing.",
    "limitation": "Not stated in the abstract."
  },
  "model_version": "gemini-3.5-flash-lite-cards-e3-r8",
  "input_tokens": 382,
  "output_tokens": 142
}
```

## Credentials

Two different identities are involved, and neither is an API key:

| Step | Who is authenticated | How |
|---|---|---|
| caller to Cloud Run | the person or service that calls the API | a Google identity token in the `Authorization` header; Cloud Run checks `roles/run.invoker` |
| Cloud Run to Vertex AI | the service account `surveyscout-cards` | Application Default Credentials from the Cloud Run metadata server; Vertex AI checks `roles/aiplatform.user` |

## Run locally

Locally the service uses your own Application Default Credentials
(`gcloud auth application-default login`) instead of the service account:

```bash
cd src/card-service
uv sync
GOOGLE_CLOUD_PROJECT=surveyscout-ac215 \
CARD_MODEL=projects/699068972939/locations/us/endpoints/2239731574058778624 \
MODEL_VERSION=gemini-3.5-flash-lite-cards-e3-r8 \
uv run python -m card_service
```

| Variable | Meaning | Default |
|---|---|---|
| `GOOGLE_CLOUD_PROJECT` | the project that holds the model | required |
| `CARD_MODEL` | the endpoint of a tuned model, or the name of a base model | required |
| `GOOGLE_CLOUD_LOCATION` | where the model is | `us` |
| `MODEL_VERSION` | the name reported by `/health` and written to the logs | `unversioned` |
| `PORT` | the port to listen on; Cloud Run sets it | `8080` |

## Deploy

One-time setup of the project (the Artifact Registry repository `surveyscout` already exists from
[ml-workflow](../ml-workflow/README.md)):

```bash
gcloud services enable run.googleapis.com --project surveyscout-ac215
gcloud iam service-accounts create surveyscout-cards --project surveyscout-ac215 \
  --display-name="SurveyScout card API (Cloud Run runtime)"
gcloud projects add-iam-policy-binding surveyscout-ac215 \
  --member="serviceAccount:surveyscout-cards@surveyscout-ac215.iam.gserviceaccount.com" \
  --role=roles/aiplatform.user --condition=None
gcloud auth configure-docker us-central1-docker.pkg.dev
```

Then, for every release:

```bash
./src/card-service/deploy.sh
```

[`deploy.sh`](deploy.sh) builds the `run` stage of the [Dockerfile](Dockerfile) for
`linux/amd64` with `src/` as the build context (the image needs `src/common`), pushes it,
resolves the image digest and deploys that digest as a private service. To serve another tuned
model, pass its endpoint: `CARD_MODEL=projects/.../endpoints/... MODEL_VERSION=... ./src/card-service/deploy.sh`
creates a new revision; the previous revision stays available for a rollback.

A new role binding takes a few minutes to reach Vertex AI: the first `POST /card` after the
setup above returned 502, with `PERMISSION_DENIED` on `aiplatform.endpoints.predict` in the log,
and the same request succeeded 41 seconds later with no change.

## Logs

Cloud Run sends stdout to Cloud Logging. The service prints one JSON line per request, which
Cloud Logging stores as `jsonPayload`: the path, status, latency in milliseconds, request ID
(also returned in the `x-request-id` header), model version and, for `/card`, the arXiv ID and the
token counts. The title and the abstract are never logged. Responses with status 500 or above have
severity `ERROR`, and the model's error is logged with its stack trace but not returned to the
caller.

In [Logs Explorer](https://console.cloud.google.com/logs/query?project=surveyscout-ac215):

```text
resource.type="cloud_run_revision"
resource.labels.service_name="surveyscout-cards"
jsonPayload.message="card_request"
```

Add `severity>=ERROR` for failures. The same from a terminal:

```bash
gcloud logging read 'resource.type="cloud_run_revision"
  AND resource.labels.service_name="surveyscout-cards"
  AND jsonPayload.message="card_request" AND jsonPayload.path="/card"' \
  --project surveyscout-ac215 --freshness 1d --limit 20 \
  --format 'table(timestamp, severity, jsonPayload.status, jsonPayload.latency_ms, jsonPayload.arxiv_id, jsonPayload.output_tokens, jsonPayload.error)'
```

Both were checked against the deployed service on 2026-11-12, including the failed request above.

## Tests

`tests/` replaces the Vertex AI client with a fake, so the suite needs no network and no
credentials: 13 tests, 91% coverage (the floor in `pyproject.toml` is 85%). They check the request
sent to the model, the three kinds of answer (card, incomplete card, model error), input
validation and the log line. With Docker only:

```bash
docker build --target dev -t surveyscout-card-service-dev -f src/card-service/Dockerfile src
docker run --rm surveyscout-card-service-dev
```

The test files stay local, like the other suites on the source-only `milestone3` branch.

## Status and limits

- Implemented and verified on the deployed service: `/health`, `/model-info`, `/card` with the
  tuned model, private access, request logs in Cloud Logging.
- Serving the tuned model is not a claim that it is better. In the
  [evaluation](../model-training/README.md#results) the tuned models match the base model and do
  not beat it. `CARD_MODEL` can name either, so the choice is one deployment setting.
- The data-processor does not call this API yet: its card writers are still the heuristic and
  the provider APIs (OpenAI, DeepSeek). Planned: a card writer that calls `POST /card` with an
  identity token.
- One card per request; no batch endpoint, no cache, no rate limit beyond Cloud Run's maximum of
  one instance.
- No alert is configured on the error rate.
