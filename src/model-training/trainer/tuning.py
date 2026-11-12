"""The training job: Gemini supervised fine-tuning on Vertex AI, a managed (serverless) job.

We upload train.jsonl and val.jsonl to Cloud Storage and ask Vertex AI to tune a base model on
them. Google runs the job on its own hardware and trains a small adapter (LoRA) on top of the
frozen base model; we never start a machine. When the job succeeds, the tuned model is deployed
to an endpoint that is called like any other Gemini model.
"""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)

RUNNING = {"JOB_STATE_QUEUED", "JOB_STATE_PENDING", "JOB_STATE_RUNNING"}
SUCCEEDED = "JOB_STATE_SUCCEEDED"

# USD per million training tokens (Vertex AI pricing page, read 2026-11-12). Training tokens are
# the tokens of the training file times the number of epochs.
PRICE_PER_MILLION = {
    "gemini-3.5-flash-lite": 3.00,
    "gemini-3.5-flash": 10.00,
    "gemini-3.1-flash-lite": 3.00,
    "gemini-2.5-flash-lite": 1.50,
    "gemini-2.5-flash": 5.00,
    "gemini-2.5-pro": 25.00,
}


@dataclass(frozen=True)
class TuningConfig:
    """Everything that defines a tuning run; logged as the experiment's configuration."""

    base_model: str
    epochs: int
    adapter_size: int  # LoRA rank: 1, 2, 4, 8 or 16
    learning_rate_multiplier: float
    display_name: str

    def as_dict(self) -> dict:
        """The configuration as plain values."""
        return asdict(self)


def estimate_cost(base_model: str, train_tokens: int, epochs: int) -> float | None:
    """Approximate cost of a tuning run in USD, or None for a model without a known price."""
    price = PRICE_PER_MILLION.get(base_model)
    return None if price is None else round(train_tokens * epochs * price / 1_000_000, 2)


def upload(local: Path, bucket: str, name: str, project: str, storage_client: object = None) -> str:
    """Copy a file to Cloud Storage and return its gs:// address."""
    if storage_client is None:
        from google.cloud import storage

        storage_client = storage.Client(project=project)
    storage_client.bucket(bucket).blob(name).upload_from_filename(str(local))  # type: ignore[attr-defined]
    return f"gs://{bucket}/{name}"


def state_name(job: object) -> str:
    """The job state as a string such as JOB_STATE_RUNNING."""
    state = getattr(job, "state", None)
    return getattr(state, "name", None) or str(state)


def submit(client: object, config: TuningConfig, train_uri: str, val_uri: str) -> object:
    """Start a supervised tuning job and return it at once; the job runs on Vertex AI."""
    from google.genai import types

    adapter = getattr(types.AdapterSize, _ADAPTER_NAMES[config.adapter_size])
    return client.tunings.tune(  # type: ignore[attr-defined]
        base_model=config.base_model,
        training_dataset=types.TuningDataset(gcs_uri=train_uri),
        config=types.CreateTuningJobConfig(
            tuned_model_display_name=config.display_name,
            validation_dataset=types.TuningValidationDataset(gcs_uri=val_uri),
            epoch_count=config.epochs,
            adapter_size=adapter,
            learning_rate_multiplier=config.learning_rate_multiplier,
        ),
    )


_ADAPTER_NAMES = {
    1: "ADAPTER_SIZE_ONE",
    2: "ADAPTER_SIZE_TWO",
    4: "ADAPTER_SIZE_FOUR",
    8: "ADAPTER_SIZE_EIGHT",
    16: "ADAPTER_SIZE_SIXTEEN",
}


def wait(
    client: object,
    job: object,
    poll_seconds: float = 60,
    on_poll: Callable[[object, float], None] | None = None,  # (job, seconds since the start)
    sleep: Callable[[float], None] = time.sleep,
) -> object:
    """Poll the job until it leaves the queued, pending and running states."""
    started = time.monotonic()
    while state_name(job) in RUNNING:
        if on_poll:
            on_poll(job, time.monotonic() - started)
        sleep(poll_seconds)
        job = client.tunings.get(name=job.name)  # type: ignore[attr-defined]
    return job


def job_record(job: object) -> dict:
    """What we keep about a finished job: where the tuned model is and what the job consumed."""
    tuned = getattr(job, "tuned_model", None)
    stats = getattr(getattr(job, "tuning_data_stats", None), "supervised_tuning_data_stats", None)
    checkpoints = getattr(tuned, "checkpoints", None) or []  # one per epoch, the last is served
    last_step = max((int(c.step) for c in checkpoints if c.step), default=None)
    return {
        "job": job.name,  # type: ignore[attr-defined]
        "state": state_name(job),
        "base_model": getattr(job, "base_model", None),
        "tuned_model": getattr(tuned, "model", None),
        "endpoint": getattr(tuned, "endpoint", None),
        "metrics": getattr(job, "gcs_metrics_uri", None),  # the file with the training curves
        "examples": getattr(stats, "tuning_dataset_example_count", None),
        "steps": getattr(stats, "tuning_step_count", None) or last_step,
        "billable_tokens": getattr(stats, "total_billable_token_count", None),
    }


def training_curves(
    metrics_uri: str, project: str, storage_client: object = None
) -> dict[str, list[tuple[int, float]]]:
    """Read the loss and accuracy curves Vertex AI recorded for a tuning job.

    A finished job names a file in Cloud Storage with one JSON line per step and metric. This
    reads it as {metric name: [(step, value), ...]} so the curves can be logged to W&B.
    """
    if storage_client is None:
        from google.cloud import storage

        storage_client = storage.Client(project=project)
    bucket, _, path = metrics_uri.removeprefix("gs://").partition("/")
    text = storage_client.bucket(bucket).blob(path).download_as_text()  # type: ignore[attr-defined]
    curves: dict[str, list[tuple[int, float]]] = {}
    for line in text.splitlines():
        if line.strip():
            point = json.loads(line)
            name = point["metric_name"].lstrip("/")
            curves.setdefault(name, []).append((int(point["step"]), float(point["value"])))
    return curves
