"""When retraining starts: new code, new data, or by hand; never for nothing."""

import json
from unittest.mock import Mock

import pytest

from workflow import cli, trigger

FLAGS = ["--project", "test-project", "--bucket", "test-bucket"]


def bucket(files):
    return lambda path: files.get(path)


@pytest.mark.parametrize(
    ("event", "files", "run", "why"),
    [
        ("push", {}, True, "code changed"),
        ("workflow_dispatch", {}, True, "by hand"),
        ("pull_request", {}, False, "no retraining"),
        ("schedule", {}, False, "no paper snapshot"),
        ("schedule", {trigger.LATEST_SNAPSHOT: "raw-2\n"}, True, "no model recorded"),
        (
            "schedule",
            {
                trigger.LATEST_SNAPSHOT: "raw-2\n",
                trigger.PRODUCTION: json.dumps({"snapshot": "raw-2"}),
            },
            False,
            "no new data",
        ),
        (
            "schedule",
            {
                trigger.LATEST_SNAPSHOT: "raw-3\n",
                trigger.PRODUCTION: json.dumps({"snapshot": "raw-2"}),
            },
            True,
            "new paper snapshot raw-3",
        ),
    ],
)
def test_decide(event, files, run, why):
    decision = trigger.decide(event, bucket(files))
    assert decision.run is run
    assert why in decision.reason


def test_a_push_can_skip_retraining():
    assert trigger.decide("push", bucket({}), "docs: typo [skip retrain]").run is False
    assert trigger.decide("push", bucket({}), "fix: the gate").run is True
    args = cli.build_parser().parse_args(
        ["decide", "--event", "push", "--message", "x [skip retrain]"]
    )
    assert cli.run_decide(args).run is False


def test_decide_writes_the_github_output(tmp_path, monkeypatch):
    output, summary = tmp_path / "output", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    args = cli.build_parser().parse_args([*FLAGS, "decide", "--event", "schedule"])
    files = {trigger.LATEST_SNAPSHOT: "raw-3", trigger.PRODUCTION: '{"snapshot": "raw-2"}'}
    assert cli.run_decide(args, bucket(files)).run is True
    assert output.read_text() == "run=true\n"
    assert "Retrain: yes" in summary.read_text()
    monkeypatch.delenv("GITHUB_STEP_SUMMARY")
    assert cli.main(["decide", "--event", "push"]) == 0
    assert output.read_text().splitlines() == ["run=true", "run=true"]


def test_schedule_reads_the_bucket(monkeypatch):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    blobs = {"data/raw/arxiv/LATEST": "raw-1"}
    client = Mock()

    def blob(path):
        return Mock(
            exists=Mock(return_value=path in blobs),
            download_as_text=Mock(return_value=blobs.get(path)),
        )

    client.bucket.return_value.blob.side_effect = blob
    read = trigger.bucket_reader("test-bucket", "test-project", client)
    assert read("data/raw/arxiv/LATEST") == "raw-1"
    assert read("data/training/production.json") is None
    client.bucket.assert_called_once_with("test-bucket")

    made = Mock(return_value=read)
    monkeypatch.setattr(trigger, "bucket_reader", made)
    args = cli.build_parser().parse_args([*FLAGS, "decide", "--event", "schedule"])
    assert cli.run_decide(args).run is True
    made.assert_called_once_with("test-bucket", "test-project")
    with pytest.raises(SystemExit, match="Missing --project"):
        cli.run_decide(cli.build_parser().parse_args(["decide", "--event", "schedule"]))
