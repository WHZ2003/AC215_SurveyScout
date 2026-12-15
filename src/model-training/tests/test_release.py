"""The release of a tuned model: the quality gate, the champion comparison and the deploy step.

Nothing here reaches Google Cloud: Vertex AI, the Cloud Run Admin API and the card API's /health
are replaced by fakes, so the tests check the decisions, not the network.
"""

import json
from types import SimpleNamespace as NS  # noqa: N814 - short fixture constructor
from unittest.mock import Mock

import pytest

from surveyscout_common.cards import CARD_FIELDS, CardDraft
from surveyscout_common.manifest import Manifest, set_latest, write_manifest
from surveyscout_common.records import PaperRecord
from trainer import cli, release, tracking

# The recorded pipeline run (model-training README, adapter size 8) and its base model
RECORDED = {"valid": 1.0, "rouge_l": 0.640, "abstain": 0.943, "support": 0.874, "invented": 0.0}
BASE = {"valid": 1.0, "rouge_l": 0.637, "abstain": 0.948, "support": 0.891, "invented": 0.022}
CARD = CardDraft(**dict.fromkeys(CARD_FIELDS, "Memory retrieval improves accuracy 90"))


def job_folder(root, scores, name="job-new", endpoint="endpoints/new"):
    """A dataset with one evaluated tuning job, laid out as run_tune and run_evaluate leave it."""
    data = root / "training" / "cards-test"
    write_manifest(data, Manifest(kind="training", version_id="cards-test",
                                  inputs={"raw-arxiv": "raw-test"}))  # fmt: skip
    set_latest(root / "training", "cards-test")
    folder = data / "jobs" / name
    folder.mkdir(parents=True)
    set_latest(data / "jobs", name)
    job = {"name": name, "endpoint": endpoint, "dataset": "cards-test", "state": "SUCCEEDED"}
    (folder / "job.json").write_text(json.dumps(job))
    evaluation = {"job": name, "dataset": "cards-test", "papers": 46, "scores": scores}
    (folder / "evaluation.json").write_text(json.dumps(evaluation))
    return folder


def options(root, command, *more):
    return cli.build_parser().parse_args(
        ["--data-dir", str(root), "--project", "p", command, *more]
    )


def test_the_recorded_model_passes_every_check():
    found = release.checks({"tuned": RECORDED, "base": BASE}, release.Thresholds())
    assert [check.name for check in found] == [
        "valid >= min", "rouge_l >= min", "support >= min", "invented <= max",
        "rouge_l >= base - 0.02",
    ]  # fmt: skip
    assert all(check.passed for check in found)


@pytest.mark.parametrize(
    ("change", "failed"),
    [
        ({"valid": 0.9}, "valid >= min"),
        ({"rouge_l": 0.5}, "rouge_l >= min"),
        ({"support": 0.8}, "support >= min"),
        ({"invented": 0.2}, "invented <= max"),
    ],
)
def test_each_threshold_stops_a_worse_model(change, failed):
    found = release.checks({"tuned": RECORDED | change}, release.Thresholds())
    assert [check.name for check in found if not check.passed][0] == failed


def test_a_model_worse_than_production_or_base_is_stopped():
    better = {"tuned": RECORDED, "production": RECORDED | {"rouge_l": 0.645}}
    assert all(c.passed for c in release.checks(better, release.Thresholds()))  # within 0.01
    worse = {"tuned": RECORDED, "production": RECORDED | {"rouge_l": 0.66}, "base": BASE}
    failed = [c.name for c in release.checks(worse, release.Thresholds()) if not c.passed]
    assert failed == ["rouge_l >= production - 0.01"]
    untuned_better = {"tuned": RECORDED, "base": BASE | {"rouge_l": 0.70}}
    failed = [c.name for c in release.checks(untuned_better, release.Thresholds()) if not c.passed]
    assert failed == ["rouge_l >= base - 0.02"]


def test_validate_writes_the_verdict_and_the_cli_stops_a_failed_model(tmp_path):
    folder = job_folder(tmp_path, {"tuned": RECORDED, "base": BASE})
    verdict = cli.run_validate(options(tmp_path, "validate"))
    assert verdict["passed"] and verdict["job"] == "job-new"
    saved = json.loads((folder / release.VALIDATION_FILE).read_text())
    assert saved["thresholds"]["min_rouge_l"] == 0.60
    assert len(saved["checks"]) == 5

    (folder / "evaluation.json").write_text(
        json.dumps(
            {
                "job": "job-new",
                "dataset": "d",
                "papers": 46,
                "scores": {"tuned": RECORDED | {"rouge_l": 0.3}},
            }
        )  # fmt: skip
    )
    with pytest.raises(SystemExit, match="failed the quality gate .rouge_l >= min."):
        cli.run_validate(options(tmp_path, "validate"))
    assert json.loads((folder / release.VALIDATION_FILE).read_text())["passed"] is False


def test_validate_needs_an_evaluation_of_the_tuned_model(tmp_path):
    folder = job_folder(tmp_path, {"base": BASE})
    with pytest.raises(SystemExit, match="no scores of the tuned model"):
        release.validate(folder, release.Thresholds())
    (folder / "evaluation.json").unlink()
    with pytest.raises(SystemExit, match="run evaluate first"):
        release.validate(folder, release.Thresholds())


class FakeSession:
    """The Cloud Run Admin API: a service, a patch that starts a rollout, an operation to poll."""

    def __init__(self, rollout_error=None):
        self.service = {
            "name": "projects/p/locations/r/services/cards",
            "uri": "https://cards.example",
            "template": {
                "revision": "cards-00001",
                "containers": [{"image": "img@sha256:1", "env": [
                    {"name": "GOOGLE_CLOUD_PROJECT", "value": "p"},
                    {"name": "CARD_MODEL", "value": "endpoints/old"},
                    {"name": "MODEL_VERSION", "value": "job-old"},
                ]}],
            },
        }  # fmt: skip
        self.patched = None
        self.polls = 0
        self.rollout_error = rollout_error

    def _answer(self, body):
        return Mock(json=Mock(return_value=body), raise_for_status=Mock())

    def get(self, url):
        if url.endswith("/operations/1"):
            self.polls += 1
            done = {"done": True, "response": {"uri": "https://cards.example",
                                               "latestReadyRevision": "cards-00002"}}  # fmt: skip
            if self.rollout_error:
                done = {"done": True, "error": self.rollout_error}
            return self._answer(done)
        return self._answer(json.loads(json.dumps(self.service)))

    def patch(self, url, json):
        self.patched = json
        return self._answer({"name": "projects/p/locations/r/operations/1", "done": False})


def service(session):
    return release.CloudRunService("p", "r", "cards", session=session)


def test_deploy_changes_only_the_model_and_records_production(tmp_path):
    folder = job_folder(tmp_path, {"tuned": RECORDED, "base": BASE})
    release.validate(folder, release.Thresholds())
    session = FakeSession()
    health = Mock(return_value={"status": "ok", "model_version": "job-new"})
    record = release.deploy(tmp_path / "training", folder, service(session), health,
                            sleep=lambda seconds: None)  # fmt: skip

    container = session.patched["template"]["containers"][0]
    assert container["image"] == "img@sha256:1"  # the image is not touched
    assert {e["name"]: e["value"] for e in container["env"]} == {
        "GOOGLE_CLOUD_PROJECT": "p", "CARD_MODEL": "endpoints/new", "MODEL_VERSION": "job-new",
    }  # fmt: skip
    assert "revision" not in session.patched["template"]
    assert session.polls == 1
    health.assert_called_once_with("https://cards.example")
    assert record["revision"] == "cards-00002" and record["snapshot"] == "raw-test"
    assert release.read_production(tmp_path / "training")["job"] == "job-new"

    # Deploying the same model again changes nothing and costs nothing
    again = release.deploy(tmp_path / "training", folder, service(FakeSession()), health)
    assert again["job"] == "job-new" and health.call_count == 1
    history = (tmp_path / "training" / release.HISTORY_FILE).read_text().splitlines()
    assert len(history) == 1


def test_deploy_refuses_a_model_without_a_passed_verdict(tmp_path):
    folder = job_folder(tmp_path, {"tuned": RECORDED | {"valid": 0.5}})
    session = FakeSession()
    with pytest.raises(SystemExit, match="has not passed validation"):
        release.deploy(tmp_path / "training", folder, service(session), Mock())
    release.validate(folder, release.Thresholds())  # the verdict exists but failed
    with pytest.raises(SystemExit, match="has not passed validation"):
        release.deploy(tmp_path / "training", folder, service(session), Mock())
    assert session.patched is None
    assert not (tmp_path / "training" / release.PRODUCTION_FILE).exists()


@pytest.mark.parametrize("failure", ["rollout", "wrong version"])
def test_a_failed_rollout_or_a_wrong_answer_is_not_recorded(tmp_path, failure):
    folder = job_folder(tmp_path, {"tuned": RECORDED})
    release.validate(folder, release.Thresholds())
    session = FakeSession(rollout_error={"message": "boom"} if failure == "rollout" else None)
    health = Mock(return_value={"model_version": "job-old"})
    with pytest.raises(RuntimeError, match="boom" if failure == "rollout" else "not job-new"):
        release.deploy(tmp_path / "training", folder, service(session), health,
                       sleep=lambda seconds: None)  # fmt: skip
    assert release.read_production(tmp_path / "training") == {}


def test_deploy_command_and_health_call(tmp_path, monkeypatch):
    folder = job_folder(tmp_path, {"tuned": RECORDED})
    release.validate(folder, release.Thresholds())
    deployed = Mock(return_value={"job": "job-new"})
    monkeypatch.setattr(release, "deploy", deployed)
    settings = options(tmp_path, "deploy", "--card-service", "cards", "--card-region", "r")
    assert cli.run_deploy(settings, service(FakeSession())) == {"job": "job-new"}
    assert deployed.call_args.args[1] == folder
    made = Mock()
    monkeypatch.setattr(release, "CloudRunService", made)
    cli.run_deploy(settings)
    made.assert_called_once_with("p", "r", "cards")

    opened = Mock()
    opened.return_value.__enter__ = Mock(return_value=NS(read=lambda *a: b'{"model_version":"v"}'))
    opened.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(release.urllib.request, "urlopen", opened)
    monkeypatch.setattr("google.oauth2.id_token.fetch_id_token", Mock(side_effect=OSError))
    assert release.health("https://cards.example/") == {"model_version": "v"}
    assert opened.call_args.args[0].full_url == "https://cards.example/health"
    monkeypatch.setattr("google.oauth2.id_token.fetch_id_token", Mock(return_value="tok"))
    release.health("https://cards.example")
    assert opened.call_args.args[0].get_header("Authorization") == "Bearer tok"


def test_evaluate_scores_the_model_in_production_on_the_same_papers(tmp_path, monkeypatch):
    papers = [
        PaperRecord(arxiv_id=f"2401.{i:05}", title="Memory retrieval",
                    abstract="Memory retrieval improves accuracy 90", source="arxiv-api")
        for i in range(30)
    ]  # fmt: skip
    snapshot = tmp_path / "raw/arxiv/raw-test"
    snapshot.mkdir(parents=True)
    (snapshot / "papers.jsonl").write_text("\n".join(p.model_dump_json() for p in papers) + "\n")
    set_latest(snapshot.parent, snapshot.name)
    writer = Mock(input_tokens=1, output_tokens=1)
    writer.write.return_value = CARD
    base = ["--teacher-model", "teacher"]
    cli.run_label(cli.build_parser().parse_args(["--data-dir", str(tmp_path), *base, "label"]),
                  writer)  # fmt: skip
    manifest = cli.run_build(cli.build_parser().parse_args(["--data-dir", str(tmp_path), *base,
                                                            "build"]))  # fmt: skip
    folder = tmp_path / "training" / manifest.version_id / "jobs" / "job-new"
    folder.mkdir(parents=True)
    set_latest(folder.parent, "job-new")
    (folder / "job.json").write_text(json.dumps({
        "name": "job-new", "endpoint": "endpoints/new", "state": "SUCCEEDED",
        "config": {"base_model": "base"},
    }))  # fmt: skip
    release.record_production(tmp_path / "training",
                              {"job": "job-old", "endpoint": "endpoints/old"})  # fmt: skip
    monkeypatch.setattr(tracking, "start_run", Mock())
    client = Mock()
    client.models.generate_content.return_value = NS(text=CARD.model_dump_json())
    result = cli.run_evaluate(
        cli.build_parser().parse_args(["--data-dir", str(tmp_path), "evaluate"]), client
    )
    assert set(result["scores"]) == {"base", "tuned", "production"}
    assert result["production"] == "job-old"
    called = {c.kwargs["model"] for c in client.models.generate_content.call_args_list}
    assert called == {"base", "endpoints/new", "endpoints/old"}
