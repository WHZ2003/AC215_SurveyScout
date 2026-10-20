# model-training

Trains and evaluates models, locally or on Vertex AI, and saves artifacts to GCS (the course
template's placeholder). Nothing runs here yet: SurveyScout fine-tunes no model (TF advice), and
the MS2 pipeline needs no training step.

Planned for MS3:

- **Gold sets** from survey papers: a survey's references that are in the library are the papers
  a good review should find; the survey's date becomes the `year_max` of its evaluation runs.
- **A relevance model trained on them**: logistic regression over Jev's answers to a few yes-or-no
  questions per (subtopic, paper) and the retrieval scores, compared with Jev alone and the LLM
  alone; experiments tracked in Weights & Biases, training on Vertex AI.
- The evaluation of the review harness against B0, B1 and Codex over MCP
  ([docs/architecture.md](../../docs/architecture.md#evaluation-plan-from-ms1)).

Same layout as every service: `Dockerfile` (build, dev and run stages), `pyproject.toml` with
`uv.lock`, `README.md`, the code and `tests/`.
