"""Experiment tracking with Weights & Biases: one run per tuning job.

The run holds everything needed to compare and reproduce a job: the configuration (base model,
epochs, adapter size, learning rate, dataset version), what the job consumed, the loss curves
Vertex AI recorded, and the evaluation on the test split. `tune` starts the run and `evaluate`
resumes the same run by its id, so one page shows the whole experiment.
"""

import base64
import os

from surveyscout_common.cards import CARD_FIELDS, CardDraft

STEP = "tuning_step"
SECRETS_API = "https://secretmanager.googleapis.com/v1"


def load_api_key(session: object | None = None) -> bool:
    """In the cloud, read the W&B key from Secret Manager; returns whether it did.

    A pipeline step has no laptop login. Its service account may read one secret, named by
    WANDB_SECRET (projects/<project>/secrets/<name>/versions/latest), so the key is never in
    the image, the pipeline definition or the logs. A key already in the environment wins.
    """
    name = os.environ.get("WANDB_SECRET", "")
    if not name or os.environ.get("WANDB_API_KEY"):
        return False
    if session is None:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        scopes = ["https://www.googleapis.com/auth/cloud-platform"]
        session = AuthorizedSession(google.auth.default(scopes=scopes)[0])
    response = session.get(f"{SECRETS_API}/{name}:access", timeout=30)  # type: ignore[attr-defined]
    response.raise_for_status()
    data = response.json()["payload"]["data"]
    os.environ["WANDB_API_KEY"] = base64.b64decode(data).decode().strip()
    return True


def start_run(
    project: str,
    entity: str | None,
    name: str,
    config: dict,
    run_id: str | None = None,  # resume this run instead of starting a new one
) -> object:
    """Start or resume a W&B run. WANDB_MODE=offline or disabled works without an account."""
    import wandb

    load_api_key()
    return wandb.init(
        project=project,
        entity=entity or None,
        name=name,
        id=run_id,
        resume="allow",
        job_type="fine-tune",
        config=config,
    )


def log_curves(run: object, curves: dict[str, list[tuple[int, float]]]) -> int:
    """Replay the job's training and validation curves into the run; returns the step count."""
    by_step: dict[int, dict[str, float]] = {}
    for name, points in curves.items():
        for step, value in points:
            by_step.setdefault(step, {})[name] = value
    run.define_metric(STEP)  # type: ignore[attr-defined]
    run.define_metric("*", step_metric=STEP)  # type: ignore[attr-defined]
    for step in sorted(by_step):
        run.log(by_step[step] | {STEP: step})  # type: ignore[attr-defined]
    return len(by_step)


def log_evaluation(
    run: object,
    scores: dict[str, dict[str, float]],  # system -> measure -> mean over the test papers
    examples: list[dict],  # per paper: arxiv_id, title, teacher and one card per system
) -> None:
    """Log the test scores as summary values and a few example cards as a table."""
    import wandb

    flat = {
        f"{system}/{name}": value for system, row in scores.items() for name, value in row.items()
    }
    run.summary.update(flat)  # type: ignore[attr-defined]
    systems = list(scores)
    measures = list(next(iter(scores.values()), {}))
    score_table = wandb.Table(
        columns=["system", *measures],
        data=[[system, *(scores[system][m] for m in measures)] for system in systems],
    )
    card_table = wandb.Table(columns=["arxiv_id", "title", "field", "teacher", *systems])
    for example in examples:
        for field in CARD_FIELDS:
            card_table.add_data(
                example["arxiv_id"],
                example["title"],
                field,
                _field(example["teacher"], field),
                *(_field(example[system], field) for system in systems),
            )
    run.log({"evaluation/scores": score_table, "evaluation/cards": card_table})  # type: ignore[attr-defined]


def _field(card: CardDraft | None, field: str) -> str:
    """One field of a card, or a marker when the model's answer was not a valid card."""
    return getattr(card, field) if card is not None else "(invalid card)"
