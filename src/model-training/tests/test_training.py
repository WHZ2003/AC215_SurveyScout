"""Offline training lifecycle, data split isolation and model evaluation contracts."""

import base64
import json
from types import SimpleNamespace as NS  # noqa: N814 - short fixture constructor
from unittest.mock import Mock

import pytest

from surveyscout_common.cards import CARD_FIELDS, NOT_STATED, CardDraft
from surveyscout_common.manifest import set_latest
from surveyscout_common.records import PaperRecord
from trainer import cli, dataset, metrics, models, tracking, tuning

CARD = CardDraft(**dict.fromkeys(CARD_FIELDS, "Memory retrieval improves accuracy 90"))


@pytest.fixture
def corpus(tmp_path):
    records = [
        PaperRecord(
            arxiv_id=f"2401.{i:05}",
            title="Memory retrieval",
            abstract="Memory retrieval improves accuracy 90",
            source="arxiv-api",
        )
        for i in range(50)
    ]
    snapshot = tmp_path / "raw/arxiv/raw-test"
    snapshot.mkdir(parents=True)
    (snapshot / "papers.jsonl").write_text(
        "\n".join(p.model_dump_json() for p in records) + "\n\n", encoding="utf-8"
    )
    set_latest(snapshot.parent, snapshot.name)
    return tmp_path, records


def args(root, command, *options):
    return cli.build_parser().parse_args(
        [
            "--data-dir",
            str(root),
            "--project",
            "project",
            "--bucket",
            "bucket",
            "--teacher-model",
            "teacher",
            command,
            *options,
        ]
    )


def prepare(corpus):
    root, records = corpus
    writer = Mock(input_tokens=100, output_tokens=50)
    writer.write.return_value = CARD
    assert cli.run_label(args(root, "label"), writer) == 50
    manifest = cli.run_build(args(root, "build"))
    return root, records, manifest


def test_dataset_is_reproducible_disjoint_and_resumable(corpus):
    root, records, manifest = prepare(corpus)
    assert cli.run_label(args(root, "label"), Mock()) == 50
    assert cli.run_build(args(root, "build")).version_id == manifest.version_id
    folder = root / "training" / manifest.version_id
    splits = dataset.read_split_ids(folder)
    assert all(splits.values())
    assert set(splits["train"]).isdisjoint(splits["test"])
    assert set(splits["val"]).isdisjoint(splits["test"])
    assert sum(map(len, splits.values())) == len(records)
    assert dataset.dataset_manifest(folder).version_id == manifest.version_id
    assert len(dataset.read_papers(root / "raw/arxiv/raw-test")) == 50
    for split, ids in splits.items():
        rows = [json.loads(line) for line in (folder / f"{split}.jsonl").read_text().splitlines()]
        assert len(rows) == len(ids)
        assert all(row["contents"][0]["role"] == "user" for row in rows)
    with pytest.raises(ValueError, match="No paper"):
        dataset.build(root, records, {}, "raw-test", "teacher")
    path = root / "incomplete.jsonl"
    dataset.append_card(path, "bad", CardDraft(**dict.fromkeys(CARD_FIELDS, "...")))
    with path.open("a") as handle:
        handle.write("\n")
    assert dataset.read_cards(path) == {}
    assert dataset.read_library_cards(root / "missing.jsonl") == {}
    assert dataset.read_cards(root / "missing.jsonl") == {}


def test_model_usage_failures_and_metric_grounding(corpus, monkeypatch):
    _, records = corpus
    client = Mock()
    client.models.generate_content.return_value = NS(
        text=CARD.model_dump_json(),
        usage_metadata=NS(prompt_token_count=10, candidates_token_count=5, thoughts_token_count=2),
    )
    model = models.GeminiCardModel("test", client, "MINIMAL")
    completed = []
    assert models.write_many(model.write, records, lambda p, c: completed.append(c)) == 50
    assert model.input_tokens == 500 and model.output_tokens == 350
    assert completed == [CARD] * 50
    client.models.generate_content.side_effect = RuntimeError("mock failure")
    assert models.write_many(model.write, records[:2], lambda p, c: None) == 0
    for text in [None, "bad JSON", "{}", json.dumps(dict.fromkeys(CARD_FIELDS, "..."))]:
        assert models.parse_card(text) is None
    scores = metrics.score_card(CARD, CARD, records[0])
    assert scores["rouge_l"] == 1 and scores["support"] == 1
    assert scores["invented"] == 0
    invented = CARD.model_copy(update={"key_result": "Accuracy 999"})
    assert metrics.score_card(invented, CARD, records[0])["invented"] == 1
    assert metrics.score_card(None, CARD, records[0])["valid"] == 0
    silent = CardDraft(**dict.fromkeys(CARD_FIELDS, NOT_STATED))
    assert metrics.score_card(silent, silent, records[0])["support"] == 1
    assert metrics.rouge_l("", "text") == metrics.rouge_l("other", "text") == 0
    assert metrics.average([scores]) == scores
    assert metrics.average([]) == {}
    factory = Mock()
    monkeypatch.setattr("google.genai.Client", factory)
    models.make_client("project", "us")
    assert factory.call_args.kwargs["vertexai"] is True


@pytest.mark.parametrize("failed", [False, True])
def test_tuning_resume_evaluate_and_failure(corpus, monkeypatch, failed):
    root, records, manifest = prepare(corpus)
    run = Mock(id="run-id")
    monkeypatch.setattr(tracking, "start_run", Mock(return_value=run))
    client, storage = Mock(), Mock()
    initial = NS(name="jobs/1", state="JOB_STATE_RUNNING")
    final = NS(
        name="jobs/1",
        state="JOB_STATE_FAILED" if failed else tuning.SUCCEEDED,
        tuned_model=NS(model="tuned", endpoint="endpoint/test", checkpoints=[NS(step=3)]),
        gcs_metrics_uri="gs://bucket/metrics",
    )
    client.tunings.tune.return_value = initial
    client.tunings.get.return_value = final
    storage.bucket.return_value.blob.return_value.download_as_text.return_value = (
        '\n{"metric_name":"/loss","step":1,"value":0.5}\n'
    )
    settings = args(root, "tune", "--name", "test-job")
    if failed:
        with pytest.raises(RuntimeError, match="JOB_STATE_FAILED"):
            cli.run_tune(settings, client, storage, sleep=lambda seconds: None)
        run.finish.assert_called_once_with(exit_code=1)
        return
    result = cli.run_tune(settings, client, storage, sleep=lambda seconds: None)
    assert result["endpoint"] == "endpoint/test" and result["steps"] == 3
    assert client.tunings.tune.call_count == 1
    cli.run_tune(settings, client, storage, sleep=lambda seconds: None)
    assert client.tunings.tune.call_count == 1  # reattach, do not pay twice
    library = root / "library/cards.jsonl"
    library.parent.mkdir()
    library.write_text(
        "\n".join(json.dumps({"arxiv_id": p.arxiv_id, **CARD.model_dump()}) for p in records)
        + "\n\n"
    )
    client.models.generate_content.return_value = NS(text=CARD.model_dump_json())
    evaluated = cli.run_evaluate(args(root, "evaluate"), client)
    assert set(evaluated["scores"]) == {"heuristic", "base", "tuned"}
    assert evaluated["papers"] == manifest.counts["test"]
    assert evaluated["scores"]["tuned"]["rouge_l"] == 1
    folder = root / "training" / manifest.version_id / "jobs/test-job"
    assert (folder / "evaluation.json").is_file()
    result["endpoint"] = None
    (folder / cli.JOB_FILE).write_text(json.dumps(result))
    with pytest.raises(SystemExit, match="no tuned endpoint"):
        cli.run_evaluate(args(root, "evaluate"), client)


def test_tracking_and_cli_guards(monkeypatch, corpus):
    root, _ = corpus
    monkeypatch.delenv("WANDB_SECRET", raising=False)
    monkeypatch.delenv("WANDB_API_KEY", raising=False)
    assert tracking.load_api_key() is False
    monkeypatch.setenv("WANDB_SECRET", "projects/test/secrets/test/versions/latest")
    session = Mock()
    session.get.return_value.json.return_value = {
        "payload": {"data": base64.b64encode(b"fake-test-value").decode()}
    }
    assert tracking.load_api_key(session) is True
    assert tracking.load_api_key(session) is False
    init = Mock()
    monkeypatch.setattr("wandb.init", init)
    tracking.start_run("project", "", "name", {}, "run-id")
    assert init.call_args.kwargs["id"] == "run-id"
    run = Mock()
    assert tracking.log_curves(run, {"loss": [(2, 0.1), (1, 0.5)]}) == 2
    assert run.log.call_args_list[0].args[0]["tuning_step"] == 1
    tracking.log_evaluation(
        run,
        {"student": {"valid": 0}},
        [{"arxiv_id": "1", "title": "Title", "teacher": CARD, "student": None}],
    )
    run.summary.update.assert_called_with({"student/valid": 0})
    assert tuning.estimate_cost("unknown", 100, 3) is None
    assert tuning.estimate_cost("gemini-3.5-flash-lite", 1_000_000, 3) == 9
    assert cli.main(["help"]) == 0
    label = args(root, "label")
    label.project = ""
    with pytest.raises(SystemExit, match="project"):
        cli.run_label(label)
    build = Mock()
    monkeypatch.setattr(cli, "run_build", build)
    assert cli.main(["build"]) == 0
    build.assert_called_once()
