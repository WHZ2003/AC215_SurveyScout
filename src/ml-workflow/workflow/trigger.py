"""When to retrain: decide whether a GitHub Actions event should start a pipeline run.

    push               the training code changed on main: retrain, the code may change the model,
                       unless the pushed commit's message says [skip retrain]
    workflow_dispatch  someone asked for a run: retrain
    schedule           retrain only when the bucket holds a paper snapshot that the model in
                       production was not trained on, that is, when there is new data

The decision reads two small files in the bucket: `data/raw/arxiv/LATEST`, written by the data
pipeline when it collects a new snapshot, and `data/training/production.json`, written by the
pipeline's deploy step. It never starts anything itself; the workflow submits the run.
"""

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)

SKIP = "[skip retrain]"  # in a commit message: push the code without paying for a training run
LATEST_SNAPSHOT = "data/raw/arxiv/LATEST"
PRODUCTION = "data/training/production.json"


@dataclass(frozen=True)
class Decision:
    """Whether to run the pipeline, and why, in one line for the job summary."""

    run: bool
    reason: str


def decide(event: str, read: Callable[[str], str | None], message: str = "") -> Decision:
    """Decide for one event; `read` returns a bucket file's text, or None when it is missing."""
    if event == "push":
        if SKIP in message:
            return Decision(False, f"the pushed commit asks to {SKIP[1:-1]}")
        return Decision(True, "the training code changed on main")
    if event == "workflow_dispatch":
        return Decision(True, "started by hand")
    if event != "schedule":
        return Decision(False, f"no retraining on a {event} event")
    latest = (read(LATEST_SNAPSHOT) or "").strip()
    if not latest:
        return Decision(False, f"no paper snapshot in the bucket ({LATEST_SNAPSHOT})")
    production = read(PRODUCTION)
    if production is None:
        return Decision(True, f"no model recorded in production; latest snapshot {latest}")
    trained_on = json.loads(production).get("snapshot", "")
    if trained_on == latest:
        return Decision(False, f"the model in production was trained on {latest}: no new data")
    return Decision(True, f"new paper snapshot {latest} (production was trained on {trained_on})")


def bucket_reader(bucket: str, project: str, client: object = None) -> Callable[[str], str | None]:
    """Read a file of the bucket as text, or None when it does not exist."""
    if client is None:
        from google.cloud import storage

        client = storage.Client(project=project)
    folder = client.bucket(bucket)  # type: ignore[attr-defined]

    def read(path: str) -> str | None:
        blob = folder.blob(path)
        return blob.download_as_text() if blob.exists() else None

    return read
