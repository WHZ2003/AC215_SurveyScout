"""Compile the real pipeline offline and inspect dependencies before any cloud submission."""

from unittest.mock import Mock

import pytest
import yaml

from workflow import cli
from workflow.pipeline import Settings

FLAGS = ["--project", "test-project", "--bucket", "test-bucket", "--image", "trainer:test"]


def test_compiled_pipeline_orders_uncached_steps(tmp_path):
    output = tmp_path / "pipeline.yaml"
    assert cli.main([*FLAGS, "compile", "--output", str(output)]) == 0
    pipeline = yaml.safe_load(output.read_text())
    tasks = pipeline["root"]["dag"]["tasks"]
    assert sorted(tasks) == ["build", "deploy", "evaluate", "label", "tune", "validate"]
    assert tasks["build"]["dependentTasks"] == ["label"]
    assert tasks["tune"]["dependentTasks"] == ["build"]
    assert tasks["evaluate"]["dependentTasks"] == ["tune"]
    assert tasks["validate"]["dependentTasks"] == ["evaluate"]
    assert tasks["deploy"]["dependentTasks"] == ["validate"]  # only after the quality gate
    executors = pipeline["deploymentSpec"]["executors"]
    commands = {name: spec["container"]["args"][0] for name, spec in executors.items()}
    assert commands["exec-deploy"] == "deploy" and commands["exec-validate"] == "validate"
    assert all(not t.get("cachingOptions", {}).get("enableCache", False) for t in tasks.values())
    env = Settings("img", "project", "bucket").environment()
    assert env["DATA_DIR"] == "/gcs/bucket/data"
    assert env["WANDB_MODE"] == "disabled"
    assert env["CARD_SERVICE"] == "surveyscout-cards"
    assert env["CARD_SERVICE_REGION"] == "us-central1"
    env = Settings(
        "img", "project", "bucket", wandb_entity="team", wandb_secret="secret"
    ).environment()
    assert env["WANDB_SECRET"] == "secret"
    assert env["WANDB_ENTITY"] == "team"
    assert "WANDB_API_KEY" not in env
    assert "WANDB_MODE" not in env


@pytest.mark.parametrize("no_wait", [False, True])
def test_submit_and_wait_are_explicit(no_wait):
    args = cli.build_parser().parse_args(
        [
            *FLAGS,
            "--service-account",
            "test@example.test",
            "run",
            *(["--no-wait"] if no_wait else []),
        ]
    )
    job_class = Mock()
    job = cli.run_pipeline(args, job_class)
    job.submit.assert_called_once_with(service_account="test@example.test")
    assert job.wait.call_count == (0 if no_wait else 1)
    assert job_class.call_args.kwargs["enable_caching"] is False
    assert job_class.call_args.kwargs["parameter_values"]["adapter_size"] == 4


def test_missing_settings_stop_before_cloud(monkeypatch):
    for name in ["GOOGLE_CLOUD_PROJECT", "GCS_BUCKET", "TRAINER_IMAGE", "PIPELINE_SERVICE_ACCOUNT"]:
        monkeypatch.delenv(name, raising=False)
    assert cli.main(["help"]) == 0
    with pytest.raises(SystemExit, match="Missing --project"):
        cli.main(["compile"])
    with pytest.raises(SystemExit, match="service-account"):
        cli.main([*FLAGS, "run"])
