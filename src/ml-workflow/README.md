# ml-workflow

Runs the training workflow of the card writer as one automated pipeline on **Vertex AI
Pipelines**: data preprocessing, model training and evaluation, in order, with one command.

```mermaid
flowchart LR
    L[label<br/>teacher writes the<br/>missing reference cards] --> B[build<br/>train / validation / test<br/>files, versioned]
    B --> T[tune<br/>supervised tuning job<br/>on Vertex AI, W&B run]
    T --> E[evaluate<br/>heuristic vs base vs tuned<br/>on the test papers]
    L & B & T & E <--> D[(gs://bucket/data<br/>mounted at /gcs/bucket/data)]
```

| Step | Course term | What runs | Reads | Writes |
|---|---|---|---|---|
| `label` | data preprocessing | `trainer.cli label` | the paper snapshot | `training/teacher/<teacher>/cards.jsonl` |
| `build` | data preprocessing | `trainer.cli build` | papers and teacher cards | `training/<dataset>/{train,val,test}.jsonl`, manifest |
| `tune` | model training | `trainer.cli tune` | the dataset | a Vertex AI tuning job, `jobs/<job>/job.json`, a W&B run |
| `evaluate` | evaluation | `trainer.cli evaluate` | the test split, the tuned endpoint | `evaluation.json`, scores in the same W&B run |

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

8 tests compile the pipeline and check the definition Vertex AI would receive: the four steps
and their order, the image and command of each step, the environment, the parameters, and that
no key is in it. Submitting is tested with a fake `PipelineJob`; no test needs a network. Like
the other test suites they are not published on this source-only branch (see the
[root README](../../README.md)); with the test files in `tests/`, `uv run pytest` runs them.

## Limits and next steps

- The pipeline covers the model workflow. Collecting papers and building the library still run
  with Docker Compose (`make pipeline`); the paper snapshot is copied to the bucket by hand.
- In the pipeline the `tune` step could not read the loss curves: the tuning job writes them to a
  bucket owned by Google, and the pipeline's service account got a 403 there. The step logs the
  error and goes on. The curves of the recorded run were added by running `tune` again from a
  laptop with the same settings, which re-attaches to the finished job and costs nothing.
- A run is started by hand. A schedule, and a quality gate that only promotes a tuned model that
  beats the current one on the test split, are planned with the deployment work.
