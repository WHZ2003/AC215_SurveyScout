"""Command line of the ML workflow. Run `python -m workflow.cli help` for the commands.

    compile    write the pipeline definition to a YAML file (offline, nothing is submitted)
    run        compile, submit the pipeline to Vertex AI Pipelines and wait for it
    decide     whether a GitHub Actions event should retrain (new code, new data, by hand)

Every option has an environment variable:

    GOOGLE_CLOUD_PROJECT        the Google Cloud project                    (required)
    GCS_BUCKET                  bucket with the data folder                 (required)
    TRAINER_IMAGE               the model-training image in Artifact Registry (required)
    PIPELINE_SERVICE_ACCOUNT    the account the steps run as                (required for run)
    PIPELINE_REGION             where the pipeline runs                     us-central1
    GOOGLE_CLOUD_LOCATION       where Gemini models are called and tuned    us
    WANDB_SECRET                Secret Manager version with the W&B key     (empty: no tracking)
    WANDB_PROJECT, WANDB_ENTITY where the runs are logged                   surveyscout, default
    CARD_SERVICE                the Cloud Run service of the card API       surveyscout-cards
    CARD_SERVICE_REGION         its region                                  us-central1

No key is passed here: the steps run as the service account, and the W&B key stays in Secret
Manager, where only that account can read it.
"""

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path

from kfp import compiler

from workflow import trigger
from workflow.pipeline import PIPELINE_NAME, Settings, build_pipeline

log = logging.getLogger("workflow")


def _require(args: argparse.Namespace, *names: str) -> None:
    """Stop with a clear message when a setting is missing."""
    missing = [name for name in names if not getattr(args, name)]
    if missing:
        flags = ", ".join("--" + name.replace("_", "-") for name in missing)
        raise SystemExit(f"Missing {flags} (or the environment variable; see `help`)")


def _settings(args: argparse.Namespace) -> Settings:
    """The pipeline settings from the command line."""
    _require(args, "project", "bucket", "image")
    return Settings(
        image=args.image,
        project=args.project,
        bucket=args.bucket,
        location=args.location,
        wandb_project=args.wandb_project,
        wandb_entity=args.wandb_entity,
        wandb_secret=args.wandb_secret,
        card_service=args.card_service,
        card_region=args.card_region,
    )


def run_compile(args: argparse.Namespace) -> Path:
    """Write the pipeline definition, the file Vertex AI Pipelines runs."""
    compiler.Compiler().compile(build_pipeline(_settings(args)), str(args.output))
    log.info("Pipeline definition written to %s", args.output)
    return args.output


def run_pipeline(args: argparse.Namespace, job_class: type | None = None) -> object:
    """Submit one run of the pipeline; the steps run on Vertex AI as the service account."""
    _require(args, "service_account")
    if job_class is None:
        from google.cloud import aiplatform

        job_class = aiplatform.PipelineJob
    with tempfile.TemporaryDirectory() as folder:
        args.output = Path(folder) / "pipeline.yaml"
        job = job_class(
            display_name=f"{PIPELINE_NAME}-e{args.epochs}-r{args.adapter_size}",
            template_path=str(run_compile(args)),
            pipeline_root=f"gs://{args.bucket}/pipeline-root",
            parameter_values={
                "epochs": args.epochs,
                "adapter_size": args.adapter_size,
                "learning_rate_multiplier": args.learning_rate_multiplier,
            },
            enable_caching=False,
            project=args.project,
            location=args.region,
        )
        job.submit(service_account=args.service_account)
    log.info("Submitted %s", job.resource_name)
    if not args.no_wait:
        job.wait()
        log.info("Pipeline finished: %s", job.state)
    return job


def run_decide(args: argparse.Namespace, read: object = None) -> trigger.Decision:
    """Decide whether to retrain; GitHub Actions reads `run=true|false` from GITHUB_OUTPUT."""
    if read is None and args.event == "schedule":
        _require(args, "project", "bucket")
        read = trigger.bucket_reader(args.bucket, args.project)
    decision = trigger.decide(args.event, read or (lambda path: None), args.message)  # type: ignore[arg-type]
    log.info("Retrain: %s (%s)", "yes" if decision.run else "no", decision.reason)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a") as handle:
            handle.write(f"run={str(decision.run).lower()}\n")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as handle:
            handle.write(f"### Retrain: {'yes' if decision.run else 'no'}\n{decision.reason}\n")
    return decision


def build_parser() -> argparse.ArgumentParser:
    """Define the commands and their options."""
    env = os.environ.get
    parser = argparse.ArgumentParser(prog="workflow", description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", default=env("GOOGLE_CLOUD_PROJECT", ""))
    parser.add_argument("--bucket", default=env("GCS_BUCKET", ""))
    parser.add_argument("--image", default=env("TRAINER_IMAGE", ""))
    parser.add_argument("--service-account", default=env("PIPELINE_SERVICE_ACCOUNT", ""))
    parser.add_argument("--region", default=env("PIPELINE_REGION", "us-central1"))
    parser.add_argument("--location", default=env("GOOGLE_CLOUD_LOCATION", "us"))
    parser.add_argument("--wandb-secret", default=env("WANDB_SECRET", ""))
    parser.add_argument("--wandb-project", default=env("WANDB_PROJECT", "surveyscout"))
    parser.add_argument("--wandb-entity", default=env("WANDB_ENTITY", ""))
    parser.add_argument("--card-service", default=env("CARD_SERVICE", "surveyscout-cards"))
    parser.add_argument("--card-region", default=env("CARD_SERVICE_REGION", "us-central1"))
    commands = parser.add_subparsers(dest="command")

    compile_ = commands.add_parser("compile", help="write the pipeline definition")
    compile_.add_argument("--output", type=Path, default=Path("pipeline.yaml"))

    run = commands.add_parser("run", help="submit the pipeline to Vertex AI Pipelines")
    run.add_argument("--epochs", type=int, default=3)
    run.add_argument("--adapter-size", type=int, default=4, choices=[1, 2, 4, 8, 16])
    run.add_argument("--learning-rate-multiplier", type=float, default=1.0)
    run.add_argument("--no-wait", action="store_true", help="return once the run is submitted")

    decide = commands.add_parser("decide", help="whether an event should retrain")
    decide.add_argument("--event", default=env("GITHUB_EVENT_NAME", "workflow_dispatch"),
                        help="push, schedule or workflow_dispatch")  # fmt: skip
    decide.add_argument("--message", default=env("HEAD_COMMIT_MESSAGE", ""),
                        help="pushed commit message; [skip retrain] skips a push")  # fmt: skip

    commands.add_parser("help", help="show this help")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run one command."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {"compile": run_compile, "run": run_pipeline, "decide": run_decide}
    if args.command not in handlers:
        parser.print_help()
        return 0
    handlers[args.command](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
