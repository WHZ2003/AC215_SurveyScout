"""Release a tuned card writer: a quality gate, then deployment to the card API.

    validate   compare the tuned model's scores with fixed thresholds, with the base model and with
               the model in production, all measured on the same test papers; write the verdict
    deploy     point the card API (Cloud Run) at the tuned model, check that it answers with the
               new version, and record it as the model in production

A model reaches the card API only through both steps, in that order: `deploy` refuses a job
whose verdict is missing or failed. The model in production is recorded in
`training/production.json`, next to the datasets; every promotion is also appended to
`training/production-history.jsonl`, so a rollback is a deploy of an earlier job.
"""

import json
import logging
import time
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from surveyscout_common.manifest import read_manifest

log = logging.getLogger(__name__)

VALIDATION_FILE = "validation.json"
PRODUCTION_FILE = "production.json"
HISTORY_FILE = "production-history.jsonl"
TUNED, BASE, PRODUCTION = "tuned", "base", "production"


@dataclass(frozen=True)
class Thresholds:
    """What a tuned model must reach on the test papers to be deployed (metrics.py defines them).

    The absolute floors sit a little below the recorded run (valid 1.00, rouge_l 0.640, support
    0.874, invented 0.000 on 46 test papers): a model that is clearly worse is stopped, a rerun
    with the usual noise is not. The relative limits keep a model that is worse than what we
    already have, the untuned base model or the model in production, out of production.
    """

    min_valid: float = 0.98  # share of answers that parse as a complete card
    min_rouge_l: float = 0.60  # agreement with the teacher's cards
    min_support: float = 0.85  # share of the card's words found in the title or abstract
    max_invented: float = 0.05  # numbers per card that are not in the title or abstract
    max_rouge_drop_vs_base: float = 0.02  # tuning must not make the base model worse
    max_rouge_drop_vs_production: float = 0.01  # a new model must not be worse than the current


@dataclass(frozen=True)
class Check:
    """One comparison of the verdict."""

    name: str
    value: float
    limit: float
    passed: bool


def checks(scores: dict[str, dict[str, float]], thresholds: Thresholds) -> list[Check]:
    """Every check of the gate; the base and production checks need those systems' scores."""
    tuned = scores[TUNED]
    found = [
        Check("valid >= min", tuned["valid"], thresholds.min_valid,
              tuned["valid"] >= thresholds.min_valid),
        Check("rouge_l >= min", tuned["rouge_l"], thresholds.min_rouge_l,
              tuned["rouge_l"] >= thresholds.min_rouge_l),
        Check("support >= min", tuned["support"], thresholds.min_support,
              tuned["support"] >= thresholds.min_support),
        Check("invented <= max", tuned["invented"], thresholds.max_invented,
              tuned["invented"] <= thresholds.max_invented),
    ]  # fmt: skip
    for other, allowed in (
        (BASE, thresholds.max_rouge_drop_vs_base),
        (PRODUCTION, thresholds.max_rouge_drop_vs_production),
    ):
        if other in scores:
            limit = round(scores[other]["rouge_l"] - allowed, 6)
            found.append(
                Check(f"rouge_l >= {other} - {allowed}", tuned["rouge_l"], limit,
                      tuned["rouge_l"] >= limit)
            )  # fmt: skip
    return found


def validate(job_folder: Path, thresholds: Thresholds) -> dict:
    """Judge the evaluation of one tuning job and write the verdict next to it."""
    path = job_folder / "evaluation.json"
    if not path.exists():
        raise SystemExit(f"No {path.name} in {job_folder}: run evaluate first")
    evaluation = json.loads(path.read_text())
    if TUNED not in evaluation["scores"]:
        raise SystemExit(f"{path} has no scores of the tuned model")
    found = checks(evaluation["scores"], thresholds)
    verdict = {
        "job": evaluation["job"],
        "dataset": evaluation["dataset"],
        "papers": evaluation["papers"],
        "passed": all(check.passed for check in found),
        "checks": [asdict(check) for check in found],
        "thresholds": asdict(thresholds),
        "validated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (job_folder / VALIDATION_FILE).write_text(json.dumps(verdict, indent=2) + "\n")
    for check in found:
        log.info("%-4s %-30s %.3f (limit %.3f)", "ok" if check.passed else "FAIL", check.name,
                 check.value, check.limit)  # fmt: skip
    return verdict


def read_production(training_dir: Path) -> dict:
    """The record of the model in production; empty when nothing has been deployed this way."""
    path = training_dir / PRODUCTION_FILE
    return json.loads(path.read_text()) if path.exists() else {}


def record_production(training_dir: Path, record: dict) -> None:
    """Make a model the one in production and keep the promotion in the history."""
    training_dir.mkdir(parents=True, exist_ok=True)
    (training_dir / PRODUCTION_FILE).write_text(json.dumps(record, indent=2) + "\n")
    with (training_dir / HISTORY_FILE).open("a") as history:
        history.write(json.dumps(record) + "\n")


class CloudRunService:
    """The card API on Cloud Run, changed through the Cloud Run Admin API (v2).

    Only the two settings that name the model are changed, `CARD_MODEL` and `MODEL_VERSION`;
    the image, the account and the scaling stay as deployed. Cloud Run then starts a new revision
    and moves all traffic to it once it is ready.
    """

    API = "https://run.googleapis.com/v2"

    def __init__(self, project: str, region: str, service: str, session: object = None) -> None:
        """Name the service; the session defaults to Application Default Credentials."""
        if session is None:
            import google.auth
            from google.auth.transport.requests import AuthorizedSession

            credentials, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )
            session = AuthorizedSession(credentials)
        self.session = session
        self.name = f"projects/{project}/locations/{region}/services/{service}"

    def _json(self, response: object) -> dict:
        response.raise_for_status()  # type: ignore[attr-defined]
        return response.json()  # type: ignore[attr-defined]

    def get(self) -> dict:
        """The service as Cloud Run describes it."""
        return self._json(self.session.get(f"{self.API}/{self.name}"))  # type: ignore[attr-defined]

    def set_model(self, endpoint: str, version: str) -> dict:
        """Change the model settings of the running container; returns the operation."""
        service = self.get()
        container = service["template"]["containers"][0]
        env = [
            e for e in container.get("env", []) if e["name"] not in ("CARD_MODEL", "MODEL_VERSION")
        ]
        container["env"] = [*env, {"name": "CARD_MODEL", "value": endpoint},
                            {"name": "MODEL_VERSION", "value": version}]  # fmt: skip
        service["template"].pop("revision", None)  # Cloud Run names the new revision itself
        return self._json(
            self.session.patch(f"{self.API}/{self.name}", json=service)  # type: ignore[attr-defined]
        )

    def wait(self, operation: dict, poll: float, sleep: Callable[[float], None]) -> dict:
        """Wait until Cloud Run has rolled the new revision out; an error stops the deploy."""
        while not operation.get("done"):
            sleep(poll)
            operation = self._json(
                self.session.get(f"{self.API}/{operation['name']}")  # type: ignore[attr-defined]
            )
        if "error" in operation:
            raise RuntimeError(f"Cloud Run rollout failed: {operation['error']}")
        return operation.get("response", {})


def health(url: str, timeout: float = 30) -> dict:
    """GET /health of the card API, with an identity token when one can be had (private service)."""
    request = urllib.request.Request(f"{url.rstrip('/')}/health")  # noqa: S310 - an https URL
    try:
        import google.auth.transport.requests
        import google.oauth2.id_token

        token = google.oauth2.id_token.fetch_id_token(google.auth.transport.requests.Request(), url)
        request.add_header("Authorization", f"Bearer {token}")
    except Exception:  # a public service needs no token, and a laptop may not be able to mint one
        log.info("No identity token: calling /health without one")
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return json.load(response)


def deploy(
    training_dir: Path,
    job_folder: Path,
    service: CloudRunService,
    check_health: Callable[[str], dict] = health,
    poll: float = 5,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Deploy a validated tuning job to the card API and record it as the model in production."""
    verdict_path = job_folder / VALIDATION_FILE
    verdict = json.loads(verdict_path.read_text()) if verdict_path.exists() else {}
    job = json.loads((job_folder / "job.json").read_text())
    if not verdict.get("passed") or verdict.get("job") != job["name"]:
        raise SystemExit(f"{job['name']} has not passed validation: it is not deployed")
    current = read_production(training_dir)
    if current.get("endpoint") == job["endpoint"]:
        log.info("%s is already in production: nothing to deploy", job["name"])
        return current

    log.info("Deploying %s (%s) to %s", job["name"], job["endpoint"], service.name)
    served = service.wait(service.set_model(job["endpoint"], job["name"]), poll, sleep)
    url = served.get("uri") or service.get()["uri"]
    answer = check_health(url)
    if answer.get("model_version") != job["name"]:
        raise RuntimeError(f"The card API answers {answer}, not {job['name']}")
    evaluation = json.loads((job_folder / "evaluation.json").read_text())
    record = {
        "job": job["name"],
        "endpoint": job["endpoint"],
        "dataset": job["dataset"],
        "snapshot": read_manifest(job_folder.parent.parent).inputs.get("raw-arxiv", ""),
        "scores": evaluation["scores"][TUNED],
        "service": service.name,
        "revision": served.get("latestReadyRevision", ""),
        "url": url,
        "replaces": current.get("job", ""),
        "deployed_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    record_production(training_dir, record)
    log.info("%s is in production at %s", job["name"], url)
    return record
