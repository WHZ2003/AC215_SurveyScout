# model-training

Fine-tunes a small Gemini model to write SurveyScout's **paper cards**, as a managed (serverless)
tuning job on Vertex AI, with the experiment tracked in Weights & Biases.

A paper card is the five-sentence summary (contribution, method, setting, key result, limitation)
that the data-processor writes for every paper entering the library; the review workflow reads
cards instead of raw abstracts. Cards are written once per paper for the whole corpus, so the
writer has to be cheap and fast. The idea here is **distillation**: a large teacher model writes
reference cards for our 500 papers once, and a small student model is tuned to write the same
cards directly.

| Command | What it does | Output under `data/training/` |
|---|---|---|
| `label` | the teacher model writes a reference card for every paper; cached, so a second run only labels what is missing | `teacher/<teacher>/cards.jsonl` |
| `build` | joins papers and teacher cards, splits them 80/10/10 by a hash of the arXiv id, writes Gemini tuning examples | `<dataset>/{train,val,test}.jsonl`, `splits.json`, `manifest.json` |
| `tune` | uploads the files to Cloud Storage, runs a supervised tuning job on Vertex AI, waits for it, logs it to W&B | `<dataset>/jobs/<job>/job.json` |
| `evaluate` | writes cards for the test papers with the heuristic, the base model and the tuned model, scores them, logs the scores and example cards to the same W&B run | `<dataset>/jobs/<job>/evaluation.json`, `predictions.jsonl` |

`<dataset>` is a version id made from the paper snapshot, the teacher and the instructions, with
a manifest like every other dataset of the project; `LATEST` names the one the next step uses.

## How the training job works

`tune` never starts a machine. It uploads `train.jsonl` and `val.jsonl` to a bucket and asks
Vertex AI for a supervised tuning job (`client.tunings.tune` in the `google-genai` SDK). Google
runs the job on its own hardware: the base model stays frozen and a small LoRA adapter is trained
on our examples. When the job succeeds, the tuned model is deployed to an endpoint that is called
like any other Gemini model. The image of this service therefore holds no ML framework and needs
no GPU: it prepares data, submits the job and evaluates the result.

| Setting | Default | Why |
|---|---|---|
| base model (student) | `gemini-3.5-flash-lite` | the smallest current Gemini model that supports supervised tuning |
| teacher | `gemini-4-carbon` | a much larger model; only used once, to write the reference cards |
| epochs | 3 | passes over the training set |
| adapter size | 4 | the LoRA rank: how many parameters the adapter adds |
| learning rate multiplier | 1.0 | scales Google's recommended learning rate |

One tuning example is one paper: the system instruction is the card prompt
(`surveyscout_common.cards`, the same prompt the data-processor uses, so training and serving
see the same input), the user turn is the title and abstract, and the model turn is the teacher's
card as JSON.

## Experiment tracking

Each tuning job is one W&B run in the project `surveyscout`, named after its settings (for
example `gemini-3.5-flash-lite-cards-e3-r4`). The run holds:

- **config**: base model, epochs, adapter size, learning rate multiplier, dataset version,
  teacher, the number of examples per split and the estimated cost;
- **job summary**: the Vertex AI job name, the tuned model and endpoint, steps and billable tokens;
- **curves**: training and validation loss per step, read back from the metrics file the job
  writes to Cloud Storage (`gcsMetricsUri` of the tuning job). That bucket belongs to Google and
  the pipeline's service account may not read it; `tune` then logs the error and continues, and
  running `tune` again from a laptop with the same settings re-attaches and adds the curves;
- **evaluation**: one summary value per system and measure (`tuned/rouge_l`, `base/rouge_l`, ...),
  a table of the scores and a table of example cards side by side.

`evaluate` resumes the run `tune` started, so one page shows the whole experiment. The same
information is written to `job.json` and `evaluation.json` next to the dataset.

The run `gemini-3.5-flash-lite-cards-e3-r8` in W&B, with the training loss (`train_total_loss`)
and the validation loss (`eval_total_loss`) over the 77 tuning steps:

<img src="../../docs/images/ms3_wandb_run.png" alt="The W&B run gemini-3.5-flash-lite-cards-e3-r8: finished, with the loss curves" width="560">

## Evaluation

The test split (10% of the papers, never seen in training) is scored for three systems: the
heuristic card writer of the data-processor, the base model and the tuned model.

| Measure | Meaning |
|---|---|
| `valid` | the answer parsed as a card with the five fields |
| `rouge_l` | word overlap with the teacher's card (ROUGE-L F1, mean over the fields) |
| `abstain` | agreement with the teacher on which fields the abstract does not support |
| `support` | share of the card's words that occur in the title or abstract |
| `invented` | numbers in the card that do not occur in the title or abstract (lower is better) |
| `words` | length of the card |

`rouge_l` and `abstain` measure how well the student imitates the teacher. `support` and
`invented` do not use the teacher: they check the card against the paper.

## Results

Two logged runs on the same dataset (`cards-20261112-ecb6bac7`: 409 training, 45 validation and
46 test papers), 3 epochs each:

| Run | Adapter size | Started by | Steps | Training loss | Validation loss |
|---|---|---|---|---|---|
| [`gemini-3.5-flash-lite-cards-e3-r4`](https://forge.coreweave.com/wandb/zihengqi-harvard-university/surveyscout/runs/4tmndlfd) | 4 | `trainer.cli tune` on a laptop | 77 | 1.01 to 0.40 | 0.94 to 0.33 |
| [`gemini-3.5-flash-lite-cards-e3-r8`](https://forge.coreweave.com/wandb/zihengqi-harvard-university/surveyscout/runs/2b1fbxdl) | 8 | the [Vertex AI pipeline](../ml-workflow/README.md) | 77 | 1.01 to 0.41 | 0.94 to 0.33 |

The jobs took 20 and 23 minutes. Each run's record and scores (`job.json`, `evaluation.json`,
`predictions.jsonl`) are written next to the dataset, locally and in the bucket under
`data/training/<dataset>/jobs/<job>/`; saved copies are not in this source-only branch.

Quality, on the 46 test papers. Every run evaluates the heuristic and the base model again, so
the base model has two rows:

| System | `valid` | `rouge_l` | `abstain` | `support` | `invented` | `words` |
|---|---|---|---|---|---|---|
| heuristic (no model) | 1.00 | 0.266 | 0.791 | 1.000 | 0.000 | 98.9 |
| base `gemini-3.5-flash-lite`, first evaluation | 1.00 | 0.644 | 0.943 | 0.881 | 0.022 | 85.0 |
| base `gemini-3.5-flash-lite`, second evaluation | 1.00 | 0.637 | 0.948 | 0.891 | 0.022 | 84.6 |
| tuned, adapter size 4 | 1.00 | 0.627 | 0.930 | 0.865 | 0.000 | 86.7 |
| tuned, adapter size 8 | 1.00 | 0.640 | 0.943 | 0.874 | 0.000 | 87.3 |

What this shows, and what it does not:

- Both Gemini models are far closer to the teacher than the heuristic (about 0.64 against 0.27).
- **Tuning did not beat the base model.** The base model alone moved by 0.007 in `rouge_l`
  between two evaluations of the same papers, and both tuned models are within 0.02 of it: the
  differences are noise on 46 papers. The base model with the full card prompt is already a
  strong card writer, so there was little quality left to gain from 409 examples (what the
  tuned model did learn is in the next section).
- Both tuned models wrote no number that is not in the abstract (`invented` 0.000 against 0.022,
  which is one number in 46 cards). One number is not enough to call this an improvement.
- The loss curves show the jobs themselves worked: the model learned the training cards and the
  validation loss followed. A lower loss did not turn into better cards on the measures above.
- A larger adapter changed nothing we can measure.

### What the tuned model learned: the output format

A second experiment on the same 46 test papers asks what the request can leave out. A request
has three parts besides the paper: the system instruction (three sentences, about 50 tokens),
the response schema (`CardDraft`, about 220 tokens) and the JSON answer type. The training
examples hold the instruction but no schema, so the tuned model saw the five fields only in the
answers. Each row is one run with the adapter-size-8 model or the base model, minimal thinking:

| Model | Request | `valid` | `rouge_l` | `support` | `invented` | Input tokens per card |
|---|---|---|---|---|---|---|
| base | instruction and schema (what every run above uses) | 1.00 | 0.634 | 0.883 | 0.022 | 510 |
| tuned | instruction and schema | 1.00 | 0.637 | 0.878 | 0.000 | 510 |
| base | instruction, no schema | 0.00 | 0.000 | 0.000 | 0.000 | 292 |
| **tuned** | **instruction, no schema** | **1.00** | **0.672** | 0.863 | 0.022 | **292** |
| base | instruction that also names the five fields, no schema | 1.00 | 0.613 | 0.888 | 0.000 | 314 |
| base | schema, no instruction | 1.00 | 0.504 | 0.868 | 0.022 | 459 |
| tuned | schema, no instruction | 1.00 | 0.543 | 0.849 | 0.000 | 459 |
| base | neither | 0.00 | 0.000 | 0.000 | 0.000 | 241 |
| tuned | neither | 0.15 | 0.075 | 0.133 | 0.000 | 241 |

- **The tuned model learned the card format.** Without the schema it returned the five fields
  for 46 of 46 papers. The base model returned valid JSON for all 46 but with its own keys
  (`motivation`, `conclusion`, `results`; 4 answers were lists), so no answer was a card.
- **That removes 43% of the input tokens** (510 to 292 per card). `rouge_l` did not fall;
  `support` (0.863 against 0.878) and one invented number are within the noise of 46 papers.
- **The saving over a fair base prompt is small.** One more sentence in the instruction, naming
  the five fields, also makes the base model valid, at 314 tokens: the tuned model saves 22
  tokens a card (7%) against that prompt, not 43%.
- The tuned model's `rouge_l` without the schema (0.672) is the highest in the table, 0.06 above
  the base model with the field names. This is one run on 46 papers, and scores in the table
  above differ by up to 0.02 with nothing changed, so it is a result to repeat, not a claim.
- **The instruction is still needed.** Without it both models write longer cards and abstain
  less (`rouge_l` falls to about 0.5), and the tuned model alone, with no instruction and no
  schema, returns a card for only 7 of 46 papers. Three epochs on 409 examples did not make the
  prompt unnecessary.

The experiment used the tuned endpoint that already exists (no new tuning job; 9 requests per
test paper, a few cents). It was run with a one-off script that is not part of `trainer.cli`,
so `evaluate` does not reproduce this table yet.

Cost, kept apart from quality (Vertex AI prices at the time of the runs, paid from the trial credit):

| Item | Amount | Cost |
|---|---|---|
| teacher cards, once for 500 papers | `gemini-4-carbon` | about 2.7 USD |
| one tuning job | 183,265 billable tokens per epoch, 3 epochs, 3 USD per 1M tokens | about 1.65 USD |
| one evaluation | 46 test papers, two models | a few cents |

`tune` prints an estimate before it submits (2.4 USD here); it counts tokens roughly and is on the
high side. The billed amount follows the job's own token count.

So the decision for now is not to switch the data-processor to a tuned endpoint; the tuned
endpoints stay as experiments. What would change it: a larger test set, human-checked reference
cards, or a repeat of the no-schema result above on more papers. The
[card-service](../card-service/README.md) still sends the schema; dropping it there is planned,
not done.

During labelling the teacher returned 4 cards whose fields were only "..."; `label` does not
keep incomplete cards (`is_complete`), so the next run wrote them again and no placeholder card
reached the dataset.

## Run

Once per machine: a Google Cloud project with the Vertex AI and Cloud Storage APIs enabled, a
bucket, and credentials for both services.

```bash
gcloud auth application-default login     # or GOOGLE_APPLICATION_CREDENTIALS=<service account key>
wandb login                               # or WANDB_API_KEY in the environment
export GOOGLE_CLOUD_PROJECT=<project id>
export GCS_BUCKET=<bucket name>
```

The papers come from the data pipeline (`make pipeline` writes `data/raw/arxiv/` and
`data/library/cards.jsonl`). Then, locally with uv:

```bash
cd src/model-training
uv sync
uv run python -m trainer.cli label
uv run python -m trainer.cli build
uv run python -m trainer.cli tune
uv run python -m trainer.cli evaluate
uv run python -m trainer.cli validate   # the quality gate: exits with an error if a check fails
uv run python -m trainer.cli deploy     # point the card API at the validated model (Cloud Run)
```

Or in the dev image with the code mounted (the course's docker-shell pattern; it reads the
service account key from `../secrets/` like the other services):

```bash
src/model-training/docker-shell.sh
python -m trainer.cli label
```

`tune` prints the estimated cost before it submits. Running it again with the same settings
re-attaches to the job it already started instead of paying for a second one; `--force` submits
again, and other settings (`--epochs 5 --adapter-size 8`) make a new job and a new W&B run.

## Settings

| Variable | Meaning | Default |
|---|---|---|
| `DATA_DIR` | where `raw/` is read and `training/` is written | `../../data` |
| `GOOGLE_CLOUD_PROJECT` | the Google Cloud project | required for `label`, `tune`, `evaluate` |
| `GOOGLE_CLOUD_LOCATION` | where models are called and tuned | `us` |
| `GCS_BUCKET` | bucket the tuning files are uploaded to | required for `tune` |
| `TEACHER_MODEL` | the model that writes the reference cards | `gemini-4-carbon` |
| `BASE_MODEL` | the model that is tuned | `gemini-3.5-flash-lite` |
| `WANDB_PROJECT`, `WANDB_ENTITY` | where the run is logged | `surveyscout`, your default entity |
| `WANDB_MODE` | `offline` records the run locally, `disabled` turns tracking off | online |
| `WANDB_SECRET` | a Secret Manager version holding the W&B key, read at start when no key is in the environment; used by the [pipeline](../ml-workflow/README.md), whose steps have no `wandb login` | empty |
| `CARD_SERVICE`, `CARD_SERVICE_REGION` | the Cloud Run service `deploy` changes | `surveyscout-cards`, `us-central1` |

No key is passed on the command line or stored in the repository.

The six commands also run in order as one Vertex AI pipeline. The thresholds of `validate`, what
`deploy` changes, and the triggers that start the pipeline from GitHub Actions are in
[ml-workflow](../ml-workflow/README.md#quality-gate).

`evaluate` also scores the model in production (`training/production.json`, written by `deploy`)
on the same test papers when there is one, so the gate can compare the new model with it.

## Tests

The suite holds offline regression tests for reproducible dataset splits,
model calls and token accounting, tuning job recovery, failure handling and evaluation.
Cloud clients and tracking runs are mocked; no test needs credentials or a cloud project.
`tests/test_release.py` covers the quality gate (each threshold, the base and production
comparisons) and the deploy step against a fake Cloud Run Admin API: a model without a passed
verdict is refused, only the two model settings change, and a failed rollout or a wrong
`/health` answer is not recorded as production.
Run `uv run pytest`, or use the `dev` image. The configured coverage floor remains 85%.

## Limits

- The reference cards are written by a model, not by people. `rouge_l` and `abstain` therefore
  measure agreement with the teacher, not correctness; `support` and `invented` are the checks
  that do not depend on it.
- 500 abstracts from two arXiv categories is a small dataset: enough to show the whole loop
  (data, job, tracking, evaluation), not enough to claim the tuned model is better in general.
- The tuned model is served by the [card-service](../card-service/README.md) on Cloud Run, but
  the data-processor does not use it yet; that is a card writer that calls `POST /card`, planned.
