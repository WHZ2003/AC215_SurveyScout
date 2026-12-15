# ml-workflow

Runs the training workflow of the card writer as one automated pipeline on **Vertex AI
Pipelines**: data preprocessing, model training, evaluation, a quality gate and deployment, in
order, with one command. Since Milestone 5 the pipeline also starts by itself: GitHub Actions
retrains when the training code changes on `main` or when new data reaches the bucket
([Automated retraining](#automated-retraining)), and only a model that passes the gate replaces
the one the card API serves ([Quality gate](#quality-gate)).

```mermaid
flowchart LR
    G{{GitHub Actions<br/>code change, new data,<br/>or by hand}} --> L
    L[label<br/>teacher writes the<br/>missing reference cards] --> B[build<br/>train / validation / test<br/>files, versioned]
    B --> T[tune<br/>supervised tuning job<br/>on Vertex AI, W&B run]
    T --> E[evaluate<br/>heuristic, base, production<br/>and tuned on the test papers]
    E --> V{validate<br/>quality gate}
    V -- passes --> P[deploy<br/>card API on Cloud Run<br/>serves the new model]
    V -- fails --> X[run fails;<br/>production unchanged]
    L & B & T & E & V & P <--> D[(gs://bucket/data<br/>mounted at /gcs/bucket/data)]
```

| Step | Course term | What runs | Reads | Writes |
|---|---|---|---|---|
| `label` | data preprocessing | `trainer.cli label` | the paper snapshot | `training/teacher/<teacher>/cards.jsonl` |
| `build` | data preprocessing | `trainer.cli build` | papers and teacher cards | `training/<dataset>/{train,val,test}.jsonl`, manifest |
| `tune` | model training | `trainer.cli tune` | the dataset | a Vertex AI tuning job, `jobs/<job>/job.json`, a W&B run |
| `evaluate` | evaluation | `trainer.cli evaluate` | the test split, the tuned endpoint and the endpoint in production | `evaluation.json`, scores in the same W&B run |
| `validate` | model validation | `trainer.cli validate` | `evaluation.json` | `validation.json`; exits with an error when a check fails |
| `deploy` | deployment | `trainer.cli deploy` | `validation.json`, `job.json` | a new Cloud Run revision of the card API; `training/production.json` and its history |

## Design

- **The steps are the commands of [model-training](../model-training/README.md).** Each step is
  a container component that runs `python -m trainer.cli <command>` in the model-training image.
  The pipeline adds order, a cloud runtime and a record of each run; it has no training code of
  its own, so a run by hand and a pipeline run execute the same code.
- **Steps share data through the bucket, not through pipeline artifacts.** Vertex AI mounts
  Cloud Storage in every step at `/gcs/<bucket>`, so `DATA_DIR=/gcs/<bucket>/data` is the same
  versioned folder as `./data` on a laptop. A step finds the output of the step before it through
  the `LATEST` pointer, as the data pipeline does.
- **Caching is off.** A step reads and writes the shared folder, which the pipeline cannot see,
  so a cached "already done" would be wrong. Repeated work is avoided by the steps themselves:
  `label` skips papers that have a card, and `tune` re-attaches to a job with the same settings.
- **The tuning settings are pipeline parameters** (`epochs`, `adapter_size`,
  `learning_rate_multiplier`): another experiment is another run of the same pipeline, and each
  run is its own W&B run.
- **Two regions.** The pipeline runs in `us-central1`; Gemini models are called and tuned in the
  multi-region `us` (`GOOGLE_CLOUD_LOCATION`), where the current models are served.

## Quality gate

`validate` decides whether a tuned model may replace the one in production. Every number comes
from `evaluate`, which scores all systems on the **same held-out test papers** (46 in the
recorded dataset). The measures are defined in
[`trainer/metrics.py`](../model-training/trainer/metrics.py); the thresholds are in
[`trainer/release.py`](../model-training/trainer/release.py) (`Thresholds`).

| Check | Metric | Threshold | Recorded model (adapter 8) | Why |
|---|---|---|---|---|
| answers are cards | `valid`: share of answers that parse as a complete five-field card | ≥ 0.98 | 1.00 | a broken answer is a missing card in the library |
| agrees with the teacher | `rouge_l`: ROUGE-L F1 with the teacher's card, mean of the five fields | ≥ 0.60 | 0.640 | the purpose of distillation |
| stays on the paper | `support`: share of the card's words found in the title or abstract | ≥ 0.85 | 0.874 | catches a model that drifts from the source |
| invents no numbers | `invented`: numbers per card not in the title or abstract | ≤ 0.05 | 0.000 | an invented result in a card ends up in a review |
| better than not tuning | `rouge_l` of the tuned model vs the base model | at most 0.02 lower | 0.640 vs 0.637 | otherwise the base model would do |
| no regression | `rouge_l` of the tuned model vs the model in production | at most 0.01 lower | (first gated run) | a new model must not be worse than the current one |

The absolute floors sit a little below the recorded run, so the usual run-to-run noise passes
and a clearly worse model does not. The two relative checks compare like with like: the base
model and the model in production answer the same test papers in the same `evaluate` step.
When `production.json` does not exist yet, the production check is left out.

A failed check makes `validate` exit with an error. The pipeline run then fails at that step and
`deploy` never starts, so the card API keeps serving the model it had. The verdict, with every
check, its value and its limit, is saved as `validation.json` next to the job.

## Deployment

`deploy` serves the validated model from the card API
([card-service](../card-service/README.md), Cloud Run service `surveyscout-cards`):

1. It refuses a job without a passed `validation.json` (a second lock behind the pipeline order),
   and does nothing when the job is already in production.
2. It changes only `CARD_MODEL` (the tuned endpoint) and `MODEL_VERSION` (the job name) through
   the Cloud Run Admin API. The image, the account and the scaling stay as deployed; Cloud Run
   starts a new revision and moves the traffic once it is ready.
3. It calls `GET /health` and checks that the service answers with the new `MODEL_VERSION`.
4. It writes `data/training/production.json` (job, endpoint, dataset, paper snapshot, scores,
   revision) and appends the same record to `production-history.jsonl`. A rollback is
   `trainer.cli deploy --dataset <d> --job <earlier job>`.

The pipeline's service account needs two more roles for this step, once:

```bash
gcloud run services add-iam-policy-binding surveyscout-cards --region $REGION \
  --member=serviceAccount:$SA --role=roles/run.developer
gcloud iam service-accounts add-iam-policy-binding surveyscout-cards@$GOOGLE_CLOUD_PROJECT.iam.gserviceaccount.com \
  --member=serviceAccount:$SA --role=roles/iam.serviceAccountUser
```

## Automated retraining

[`.github/workflows/ml-workflow.yml`](../../.github/workflows/ml-workflow.yml) starts the
pipeline without anyone at a keyboard. `workflow.cli decide` makes the decision
([`workflow/trigger.py`](workflow/trigger.py)):

| Event | Retrains when | Reason |
|---|---|---|
| push to `main` touching `src/model-training`, `src/ml-workflow` or the shared card schema | unless the pushed commit's message contains `[skip retrain]` | the code that builds, tunes or judges the model changed |
| schedule, Mondays 07:00 UTC | the bucket's latest paper snapshot (`data/raw/arxiv/LATEST`) is not the one the model in production was trained on (`production.json`) | new data |
| Run workflow (by hand) | always | an experiment or a rerun |

The workflow first runs the model-training and ml-workflow suites; then, only if `decide` says
yes, it builds the model-training image for this commit, pushes it to Artifact Registry and
submits the pipeline with `--no-wait`. The run itself continues on Vertex AI (about 35 minutes);
whether the new model was deployed is visible in the run's `validate` and `deploy` steps and in
`production.json`.

The job signs in with Workload Identity Federation, as the GKE deploy job of the CI workflow
does: no key is stored in GitHub. The names it needs are written in the workflow file; they name
resources and are not secrets.

| Setting in the workflow | Value |
|---|---|
| workload identity provider | `projects/699068972939/locations/global/workloadIdentityPools/github/providers/surveyscout-main`, which accepts only tokens of `WHZ2003/AC215_SurveyScout` on `refs/heads/main` |
| account GitHub acts as | `surveyscout-github-ml`: Vertex AI User, Artifact Registry Writer on `surveyscout`, Storage Object Admin and Legacy Bucket Reader on the training bucket, Service Account User on `surveyscout-pipeline` |
| project, bucket | `surveyscout-ac215`, `surveyscout-ac215-training` |
| pipeline account | `surveyscout-pipeline` (it also holds Cloud Run Developer on `surveyscout-cards`, for `deploy`) |
| W&B key | the Secret Manager secret `wandb-api-key`, read by the pipeline's steps only |

The one-time setup, for another project:

```bash
export N=$(gcloud projects describe $GOOGLE_CLOUD_PROJECT --format='value(projectNumber)')
export GH=surveyscout-github-ml@$GOOGLE_CLOUD_PROJECT.iam.gserviceaccount.com
gcloud services enable iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com
gcloud iam workload-identity-pools create github --location global
gcloud iam workload-identity-pools providers create-oidc surveyscout-main --location global \
  --workload-identity-pool github --issuer-uri https://token.actions.githubusercontent.com \
  --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
  --attribute-condition "assertion.repository == 'WHZ2003/AC215_SurveyScout' && assertion.ref == 'refs/heads/main'"
gcloud iam service-accounts create surveyscout-github-ml
gcloud iam service-accounts add-iam-policy-binding $GH --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/$N/locations/global/workloadIdentityPools/github/attribute.repository/WHZ2003/AC215_SurveyScout"
gcloud projects add-iam-policy-binding $GOOGLE_CLOUD_PROJECT --member serviceAccount:$GH --role roles/aiplatform.user
gcloud artifacts repositories add-iam-policy-binding surveyscout --location $REGION \
  --member serviceAccount:$GH --role roles/artifactregistry.writer
gcloud storage buckets add-iam-policy-binding gs://$GCS_BUCKET --member serviceAccount:$GH --role roles/storage.objectAdmin
gcloud storage buckets add-iam-policy-binding gs://$GCS_BUCKET --member serviceAccount:$GH --role roles/storage.legacyBucketReader
gcloud iam service-accounts add-iam-policy-binding $SA --member serviceAccount:$GH --role roles/iam.serviceAccountUser
```

## Credentials

| Who | Authenticates with | May do |
|---|---|---|
| the person who submits | their own Google login (`gcloud auth application-default login`) or the service account key in `../secrets/` | create the pipeline run, act as the pipeline's service account |
| the steps, on Vertex AI | the service account `surveyscout-pipeline`, attached by Vertex AI: no key file | call and tune models (Vertex AI User), read and write the bucket (Storage Object Admin on that bucket), read one secret |
| W&B | an API key stored in Secret Manager as `wandb-api-key`; the step reads it at start (`WANDB_SECRET`) | log the run |

No key is in the image, in the pipeline definition, on the command line or in the repository.
Without `WANDB_SECRET` the pipeline runs with tracking disabled.

## Set up once

```bash
export GOOGLE_CLOUD_PROJECT=<project id>
export GCS_BUCKET=<bucket name>
export REGION=us-central1
export SA=surveyscout-pipeline@$GOOGLE_CLOUD_PROJECT.iam.gserviceaccount.com

gcloud services enable aiplatform.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com

# The image registry and the account the steps run as
gcloud artifacts repositories create surveyscout --repository-format=docker --location=$REGION
gcloud iam service-accounts create surveyscout-pipeline --display-name="SurveyScout training pipeline"
gcloud projects add-iam-policy-binding $GOOGLE_CLOUD_PROJECT \
  --member=serviceAccount:$SA --role=roles/aiplatform.user
gcloud storage buckets add-iam-policy-binding gs://$GCS_BUCKET \
  --member=serviceAccount:$SA --role=roles/storage.objectAdmin

# The W&B key: paste it when asked, then Ctrl-D. It is stored in Secret Manager only.
# (one region, because some organisations do not allow automatic replication)
gcloud secrets create wandb-api-key --replication-policy=user-managed --locations=$REGION
gcloud secrets versions add wandb-api-key --data-file=-
gcloud secrets add-iam-policy-binding wandb-api-key \
  --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
```

## Run the pipeline

From the repository root:

```bash
# 1. The image of the steps, for the machines Vertex AI uses (linux/amd64)
export TRAINER_IMAGE=$REGION-docker.pkg.dev/$GOOGLE_CLOUD_PROJECT/surveyscout/model-training:$(git rev-parse --short HEAD)
gcloud auth configure-docker $REGION-docker.pkg.dev
docker buildx build --platform linux/amd64 -f src/model-training/Dockerfile -t $TRAINER_IMAGE --push src

# 2. The input data: the paper snapshot of the data pipeline (and the cards already written)
gcloud storage rsync --recursive data/raw/arxiv gs://$GCS_BUCKET/data/raw/arxiv
gcloud storage cp data/library/cards.jsonl gs://$GCS_BUCKET/data/library/cards.jsonl
gcloud storage rsync --recursive data/training/teacher gs://$GCS_BUCKET/data/training/teacher   # optional: skips labelling

# 3. Submit and wait
cd src/ml-workflow
uv sync
export PIPELINE_SERVICE_ACCOUNT=$SA
export WANDB_SECRET=projects/$GOOGLE_CLOUD_PROJECT/secrets/wandb-api-key/versions/latest
uv run python -m workflow.cli run                              # the default settings
uv run python -m workflow.cli run --epochs 3 --adapter-size 8  # another experiment
```

`run` compiles the pipeline, submits it and waits; `--no-wait` returns after submitting.
`uv run python -m workflow.cli compile` only writes `pipeline.yaml`, offline, to read what would
be submitted. `src/ml-workflow/docker-shell.sh` opens the same environment in a container.

The run appears in the console under Vertex AI > Pipelines, with the graph and the state of each
step. A run costs what its tuning job costs (about 1.65 USD for 409 examples and 3 epochs) plus
a few cents for the four small machines.

In a new project the first `run` can fail at once with "Vertex AI Service Agent ... does not have
permission to access Artifact Registry repository". Vertex AI creates its own service agent on
that first call and its role needs a few minutes to take effect; nothing has run or been billed.
Wait and run the command again.

## A recorded run

`python -m workflow.cli run --adapter-size 8` on 2026-11-12, run
`surveyscout-card-tuning-20261112015304` in the project `surveyscout-ac215`: 34 minutes, all
four steps succeeded. The run and its step logs are in Vertex AI and Cloud Logging (commands
under [Logs](#logs)); saved copies are not in this source-only branch.

| Step | Time | What happened |
|---|---|---|
| `label` | 5 min, almost all of it waiting for a machine | all 500 papers already had a teacher card: nothing was labelled again |
| `build` | 2 min | wrote the same dataset version as on the laptop, `cards-20261112-ecb6bac7` |
| `tune` | 26 min | submitted the tuning job with adapter size 8, waited 23 minutes for it, started the W&B run [`gemini-3.5-flash-lite-cards-e3-r8`](https://forge.coreweave.com/wandb/zihengqi-harvard-university/surveyscout/runs/2b1fbxdl) |
| `evaluate` | 1 min | scored the 46 test papers and wrote `evaluation.json`; scores in [model-training](../model-training/README.md#results) |

The run in the Vertex AI console: four of four steps completed, with the run's duration, region,
service account and parameters on the right.

<img src="../../docs/images/ms3_vertex_pipeline.png" alt="The Vertex AI pipeline run: label, build, tune and evaluate all completed" width="720">

## Logs

Everything a step prints goes to Cloud Logging; nothing has to be configured. Each step is a
Vertex AI custom job:

```bash
# All steps of the recent runs, oldest first
gcloud logging read 'resource.type="ml_job" AND jsonPayload.message:"trainer"' \
  --project $GOOGLE_CLOUD_PROJECT --freshness 1d --order asc \
  --format 'value(timestamp, resource.labels.job_id, jsonPayload.message)'

# The pipeline run itself: submitted, step started, step failed, finished
gcloud logging read 'resource.type="aiplatform.googleapis.com/PipelineJob"' \
  --project $GOOGLE_CLOUD_PROJECT --freshness 1d
```

In the console: Vertex AI > Pipelines > the run > a step > **Logs**, or the Logs Explorer with
the same filters. Both commands were checked against the recorded run above. The lines of a step
have severity `ERROR` in Cloud Logging even when they say `INFO`: Python logging writes to
stderr, and Vertex AI marks everything from stderr as an error. Read the message, not the colour.

## Settings

| Variable | Meaning | Default |
|---|---|---|
| `GOOGLE_CLOUD_PROJECT` | the Google Cloud project | required |
| `GCS_BUCKET` | bucket with the `data/` folder; also holds `pipeline-root/` | required |
| `TRAINER_IMAGE` | the model-training image in Artifact Registry | required |
| `PIPELINE_SERVICE_ACCOUNT` | the account the steps run as | required for `run` |
| `PIPELINE_REGION` | where the pipeline runs | `us-central1` |
| `GOOGLE_CLOUD_LOCATION` | where Gemini models are called and tuned | `us` |
| `WANDB_SECRET` | Secret Manager version with the W&B key | empty: tracking disabled |
| `WANDB_PROJECT`, `WANDB_ENTITY` | where the runs are logged | `surveyscout`, the key's default entity |

## Tests

The tests compile the real pipeline and check step ordering (deploy only after validate),
disabled caching, environment settings and submission parameters. Submission uses a fake
`PipelineJob`; no cloud job is launched. `test_trigger.py` checks every retraining decision
(code change, new snapshot, same snapshot, no snapshot, by hand) against a fake bucket. The
gate and the deploy step are tested in model-training (`tests/test_release.py`) with a fake
Cloud Run Admin API. Run `uv run pytest` to run the checked-in suite.

## Limits and next steps

- The pipeline covers the model workflow. Collecting papers and building the library still run
  with Docker Compose (`make pipeline`); the paper snapshot is copied to the bucket by hand.
- In the pipeline the `tune` step could not read the loss curves: the tuning job writes them to a
  bucket owned by Google, and the pipeline's service account got a 403 there. The step logs the
  error and goes on. The curves of the recorded run were added by running `tune` again from a
  laptop with the same settings, which re-attaches to the finished job and costs nothing.
- The gate, the deploy step and the GitHub trigger are covered by tests with fakes, but have not
  yet run end to end in the cloud: the recorded run above predates them. A full run costs about
  1.65 USD. The cloud setup for it (identity pool, accounts and roles) was done on 2026-12-14.
- The model in production before Milestone 5 was deployed by hand, so there is no
  `production.json` yet. The first gated run therefore skips the production check; or record the
  current model first with `trainer.cli validate` and `trainer.cli deploy` on the recorded job.
- New data reaches the bucket by hand (`gcloud storage rsync` of a snapshot, step 2 above); the
  weekly check then picks it up. Collecting papers on a schedule is not automated.
- With 46 test papers a difference of 0.01 in `rouge_l` is within noise; the thresholds stop a
  clearly worse model, not a marginally worse one.
