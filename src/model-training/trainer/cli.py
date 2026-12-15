"""Command line of model training. Run `python -m trainer.cli help` for the commands.

The six steps, in order:

    label      a large teacher model writes a reference card for every paper (cached)
    build      papers + teacher cards -> train.jsonl, val.jsonl and test.jsonl (offline)
    tune       upload the files, run a supervised tuning job on Vertex AI, track it in W&B
    evaluate   compare the heuristic, the base model, the model in production and the tuned
               model on the test split
    validate   the quality gate: the tuned model's scores against the thresholds (release.py)
    deploy     point the card API on Cloud Run at a validated model and record it in production

Every option has an environment variable:

    DATA_DIR                where raw/ is read and training/ is written   ../../data
    GOOGLE_CLOUD_PROJECT    the Google Cloud project                       (required for the cloud)
    GOOGLE_CLOUD_LOCATION   where models are called and tuned              us
    GCS_BUCKET              bucket the tuning files are uploaded to        (required for tune)
    TEACHER_MODEL           the model that writes the reference cards      gemini-4-carbon
    BASE_MODEL              the model that is tuned                        gemini-3.5-flash-lite
    WANDB_PROJECT           Weights & Biases project                       surveyscout
    WANDB_ENTITY            Weights & Biases user or team                  (your default)
    CARD_SERVICE            the Cloud Run service of the card API          surveyscout-cards
    CARD_SERVICE_REGION     its region                                     us-central1

Credentials are never passed here: Google uses Application Default Credentials and W&B uses
`wandb login` or WANDB_API_KEY.
"""

import argparse
import json
import logging
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from surveyscout_common.manifest import Manifest, read_manifest, resolve_version, set_latest
from trainer import dataset, metrics, release, tracking, tuning
from trainer.models import GeminiCardModel, make_client, write_many

log = logging.getLogger("trainer")

# Google's advice for a tuned Gemini 3 model: the model learned to answer directly, so thinking
# only adds cost. The base model gets the same setting, so the comparison is fair.
STUDENT_THINKING = "MINIMAL"
JOB_FILE = "job.json"


def _teacher_cards(data_dir: Path, teacher: str) -> Path:
    """Where the cards of one teacher model are cached."""
    return data_dir / "training" / "teacher" / teacher / "cards.jsonl"


def _require(args: argparse.Namespace, *names: str) -> None:
    """Stop with a clear message when a cloud setting is missing."""
    missing = [name for name in names if not getattr(args, name)]
    if missing:
        flags = ", ".join("--" + name.replace("_", "-") for name in missing)
        raise SystemExit(f"Missing {flags} (or the environment variable; see `help`)")


def run_label(args: argparse.Namespace, writer: GeminiCardModel | None = None) -> int:
    """Let the teacher write a card for every paper that has none yet; returns the card count."""
    snapshot = resolve_version(args.data_dir / "raw" / "arxiv", args.snapshot)
    papers = dataset.read_papers(snapshot)[: args.limit]
    path = _teacher_cards(args.data_dir, args.teacher_model)
    done = dataset.read_cards(path)
    todo = [record for record in papers if record.arxiv_id not in done]
    log.info("%d of %d papers already have a teacher card", len(papers) - len(todo), len(papers))
    if not todo:
        return len(done)
    if writer is None:
        _require(args, "project")
        writer = GeminiCardModel(args.teacher_model, make_client(args.project, args.location))

    def keep(record: dataset.PaperRecord, card: dataset.CardDraft | None) -> None:
        """Save each card as it arrives, so an interrupted run loses nothing."""
        if card is not None:
            dataset.append_card(path, record.arxiv_id, card)

    written = write_many(writer.write, todo, keep, workers=args.workers)
    log.info(
        "%s wrote %d of %d cards (%d input and %d output tokens)",
        args.teacher_model, written, len(todo), writer.input_tokens, writer.output_tokens,
    )  # fmt: skip
    return len(done) + written


def run_build(args: argparse.Namespace) -> Manifest:
    """Join the papers with the teacher's cards and write the three split files."""
    snapshot = resolve_version(args.data_dir / "raw" / "arxiv", args.snapshot)
    cards = dataset.read_cards(_teacher_cards(args.data_dir, args.teacher_model))
    manifest = dataset.build(
        args.data_dir, dataset.read_papers(snapshot), cards, snapshot.name, args.teacher_model
    )
    log.info("Dataset %s: %s", manifest.version_id, manifest.counts)
    return manifest


def _write_job(folder: Path, record: dict) -> None:
    """Save what we know about a tuning job next to its dataset."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / JOB_FILE).write_text(json.dumps(record, indent=2) + "\n")


def run_tune(
    args: argparse.Namespace,
    client: object = None,
    storage_client: object = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Run one tuning job to the end and record it; rerunning re-attaches to the same job."""
    _require(args, "project", "bucket")
    data = resolve_version(args.data_dir / "training", args.dataset)
    counts = read_manifest(data).counts
    name = args.name or f"{args.base_model}-cards-e{args.epochs}-r{args.adapter_size}"
    config = tuning.TuningConfig(
        base_model=args.base_model,
        epochs=args.epochs,
        adapter_size=args.adapter_size,
        learning_rate_multiplier=args.learning_rate_multiplier,
        display_name=name,
    )
    folder = data / "jobs" / name
    previous = json.loads((folder / JOB_FILE).read_text()) if (folder / JOB_FILE).exists() else {}
    client = client or make_client(args.project, args.location)
    run = tracking.start_run(
        args.wandb_project,
        args.wandb_entity,
        name,
        config.as_dict() | {"dataset": data.name, "location": args.location} | counts,
        run_id=previous.get("wandb_run_id"),
    )

    if previous and not args.force:  # a job with this name exists: never pay for it twice
        job = client.tunings.get(name=previous["job"])  # type: ignore[attr-defined]
        log.info("Re-attached to %s (%s)", job.name, tuning.state_name(job))
    else:
        cost = tuning.estimate_cost(args.base_model, counts["train_tokens_estimate"], args.epochs)
        log.info("Submitting %s: about %s USD for %d epochs", name, cost, args.epochs)
        uris = {
            split: tuning.upload(
                data / f"{split}.jsonl",
                args.bucket,
                f"training/{data.name}/{split}.jsonl",
                args.project,
                storage_client,
            )
            for split in ("train", "val")
        }
        job = tuning.submit(client, config, uris["train"], uris["val"])
    extra = {"name": name, "dataset": data.name, "config": config.as_dict(), "wandb_run_id": run.id}  # type: ignore[attr-defined]
    _write_job(folder, tuning.job_record(job) | extra)

    def report(current: object, seconds: float) -> None:
        """One line per poll, so a long job is visibly alive."""
        log.info("%s after %d min", tuning.state_name(current), seconds // 60)

    job = tuning.wait(client, job, args.poll_seconds, report, sleep)
    record = tuning.job_record(job) | extra
    _write_job(folder, record)
    run.summary.update({f"job/{key}": value for key, value in record.items() if key != "config"})  # type: ignore[attr-defined]
    if record["state"] != tuning.SUCCEEDED:
        run.finish(exit_code=1)  # type: ignore[attr-defined]
        raise RuntimeError(f"Tuning job ended as {record['state']}: {getattr(job, 'error', None)}")
    set_latest(data / "jobs", name)
    try:
        curves = tuning.training_curves(record["metrics"], args.project, storage_client)
        log.info("Logged %d steps of training curves", tracking.log_curves(run, curves))
    except Exception:  # the curves are a bonus; the tuned model exists either way
        log.exception("Could not read the training curves of the job")
    run.finish()  # type: ignore[attr-defined]
    log.info("Tuned model endpoint: %s", record["endpoint"])
    return record


def run_evaluate(args: argparse.Namespace, client: object = None) -> dict:
    """Score the heuristic, the base model and the tuned model on the held-out test papers."""
    data = resolve_version(args.data_dir / "training", args.dataset)
    folder = resolve_version(data / "jobs", args.job)
    record = json.loads((folder / JOB_FILE).read_text())
    if not record.get("endpoint"):
        raise SystemExit(f"Job {record['name']} has no tuned endpoint yet ({record['state']})")
    manifest = read_manifest(data)
    papers = {
        record_.arxiv_id: record_
        for record_ in dataset.read_papers(
            args.data_dir / "raw" / "arxiv" / manifest.inputs["raw-arxiv"]
        )
    }
    teacher = dataset.read_cards(_teacher_cards(args.data_dir, manifest.params["teacher"]))
    test = [papers[arxiv_id] for arxiv_id in dataset.read_split_ids(data)["test"]][: args.limit]

    if client is None:
        _require(args, "project")
        client = make_client(args.project, args.location)
    base = GeminiCardModel(record["config"]["base_model"], client, STUDENT_THINKING)
    tuned = GeminiCardModel(record["endpoint"], client, STUDENT_THINKING)
    heuristic = dataset.read_library_cards(args.data_dir / "library" / "cards.jsonl")
    systems: dict[str, Callable] = {"base": base.write, "tuned": tuned.write}
    production = release.read_production(args.data_dir / "training")
    if production.get("endpoint") and production["endpoint"] != record["endpoint"]:
        # The model in production answers the same test papers, so the gate compares like with like
        systems[release.PRODUCTION] = GeminiCardModel(production["endpoint"], client,
                                                      STUDENT_THINKING).write  # fmt: skip
    if all(paper.arxiv_id in heuristic for paper in test):
        systems = {"heuristic": lambda paper: heuristic[paper.arxiv_id]} | systems

    cards: dict[str, dict[str, dataset.CardDraft | None]] = {name: {} for name in systems}
    for name, write in systems.items():
        write_many(write, test, lambda p, c, name=name: cards[name].update({p.arxiv_id: c}),
                   workers=args.workers)  # fmt: skip
    scores = {
        name: metrics.average(
            [metrics.score_card(cards[name][p.arxiv_id], teacher[p.arxiv_id], p) for p in test]
        )
        for name in systems
    }
    for name, row in scores.items():
        log.info("%-9s %s", name, {key: round(value, 3) for key, value in row.items()})

    result = {"job": record["name"], "dataset": data.name, "papers": len(test), "scores": scores}
    if release.PRODUCTION in systems:
        result["production"] = production["job"]
    (folder / "evaluation.json").write_text(json.dumps(result, indent=2) + "\n")
    with (folder / "predictions.jsonl").open("w") as handle:
        for paper in test:
            row = {name: card and card.model_dump() for name, by_id in cards.items()
                   for card in [by_id[paper.arxiv_id]]}  # fmt: skip
            handle.write(json.dumps({"arxiv_id": paper.arxiv_id} | row) + "\n")

    run = tracking.start_run(
        args.wandb_project, args.wandb_entity, record["name"], {}, record.get("wandb_run_id")
    )
    examples = [
        {"arxiv_id": p.arxiv_id, "title": p.title, "teacher": teacher[p.arxiv_id]}
        | {name: cards[name][p.arxiv_id] for name in systems}
        for p in test[: args.examples]
    ]
    tracking.log_evaluation(run, scores, examples)
    run.finish()  # type: ignore[attr-defined]
    return result


def run_validate(args: argparse.Namespace) -> dict:
    """The quality gate; a model that fails it stops the pipeline before deploy."""
    data = resolve_version(args.data_dir / "training", args.dataset)
    verdict = release.validate(resolve_version(data / "jobs", args.job), release.Thresholds())
    if not verdict["passed"]:
        failed = ", ".join(c["name"] for c in verdict["checks"] if not c["passed"])
        raise SystemExit(f"{verdict['job']} failed the quality gate ({failed}): not deployed")
    log.info("%s passed the quality gate", verdict["job"])
    return verdict


def run_deploy(args: argparse.Namespace, service: release.CloudRunService | None = None) -> dict:
    """Point the card API at a validated model and record it as the model in production."""
    data = resolve_version(args.data_dir / "training", args.dataset)
    if service is None:
        _require(args, "project")
        service = release.CloudRunService(args.project, args.card_region, args.card_service)
    return release.deploy(args.data_dir / "training", resolve_version(data / "jobs", args.job),
                          service)  # fmt: skip


def build_parser() -> argparse.ArgumentParser:
    """Define the commands and their options."""
    env = os.environ.get
    parser = argparse.ArgumentParser(prog="trainer", description=__doc__.split("\n\n")[0])
    parser.add_argument("--data-dir", type=Path, default=Path(env("DATA_DIR", "../../data")))
    parser.add_argument("--project", default=env("GOOGLE_CLOUD_PROJECT", ""))
    parser.add_argument("--location", default=env("GOOGLE_CLOUD_LOCATION", "us"))
    parser.add_argument("--bucket", default=env("GCS_BUCKET", ""))
    parser.add_argument("--teacher-model", default=env("TEACHER_MODEL", "gemini-4-carbon"))
    parser.add_argument("--base-model", default=env("BASE_MODEL", "gemini-3.5-flash-lite"))
    parser.add_argument("--wandb-project", default=env("WANDB_PROJECT", "surveyscout"))
    parser.add_argument("--wandb-entity", default=env("WANDB_ENTITY", ""))
    commands = parser.add_subparsers(dest="command")

    label = commands.add_parser("label", help="the teacher writes the reference cards")
    label.add_argument("--snapshot", default="latest", help="paper snapshot version id")
    label.add_argument("--limit", type=int, default=None, help="only the first N papers")
    label.add_argument("--workers", type=int, default=8, help="parallel requests")

    build = commands.add_parser("build", help="write train.jsonl, val.jsonl and test.jsonl")
    build.add_argument("--snapshot", default="latest", help="paper snapshot version id")

    tune = commands.add_parser("tune", help="run a supervised tuning job on Vertex AI")
    tune.add_argument("--dataset", default="latest", help="training dataset version id")
    tune.add_argument("--name", default="", help="job name; the default names the settings")
    tune.add_argument("--epochs", type=int, default=3)
    tune.add_argument("--adapter-size", type=int, default=4, choices=[1, 2, 4, 8, 16])
    tune.add_argument("--learning-rate-multiplier", type=float, default=1.0)
    tune.add_argument("--poll-seconds", type=float, default=60)
    tune.add_argument("--force", action="store_true", help="submit even if the job exists")

    evaluate = commands.add_parser("evaluate", help="score the models on the test split")
    evaluate.add_argument("--dataset", default="latest", help="training dataset version id")
    evaluate.add_argument("--job", default="latest", help="tuning job name")
    evaluate.add_argument("--limit", type=int, default=None, help="only the first N test papers")
    evaluate.add_argument("--workers", type=int, default=8, help="parallel requests")
    evaluate.add_argument("--examples", type=int, default=10, help="example cards logged to W&B")

    validate = commands.add_parser("validate", help="the quality gate of a tuned model")
    validate.add_argument("--dataset", default="latest", help="training dataset version id")
    validate.add_argument("--job", default="latest", help="tuning job name")

    deploy = commands.add_parser("deploy", help="serve a validated model from the card API")
    deploy.add_argument("--dataset", default="latest", help="training dataset version id")
    deploy.add_argument("--job", default="latest", help="tuning job name")
    deploy.add_argument("--card-service", default=env("CARD_SERVICE", "surveyscout-cards"))
    deploy.add_argument("--card-region", default=env("CARD_SERVICE_REGION", "us-central1"))

    commands.add_parser("help", help="show this help")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run one command."""
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "label": run_label,
        "build": run_build,
        "tune": run_tune,
        "evaluate": run_evaluate,
        "validate": run_validate,
        "deploy": run_deploy,
    }
    if args.command not in handlers:
        parser.print_help()
        return 0
    handlers[args.command](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
