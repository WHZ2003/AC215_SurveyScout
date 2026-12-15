"""The training workflow as a Vertex AI pipeline:
label -> build -> tune -> evaluate -> validate -> deploy.

Each step is a container component that runs one command of the model-training image
(`python -m trainer.cli <command>`), so the pipeline runs exactly the code that runs by hand.

The steps share data through the bucket. Vertex AI mounts Cloud Storage in every step at
/gcs/<bucket>, so DATA_DIR=/gcs/<bucket>/data is the same versioned data folder as ./data on a
laptop, and each step finds the output of the step before it through its LATEST pointer.

`validate` is the quality gate: it exits with an error when the tuned model misses a threshold,
so the run fails there and `deploy` never starts. Only a model that passed reaches the card API.
"""

from collections.abc import Callable
from dataclasses import dataclass

from kfp import dsl

PIPELINE_NAME = "surveyscout-card-tuning"
COMMAND = ["python", "-m", "trainer.cli"]
SCRATCH = "/tmp"  # noqa: S108 - the local disk of a step, for the files W&B writes while it runs


@dataclass(frozen=True)
class Settings:
    """Where the pipeline runs and what its steps are allowed to reach."""

    image: str  # the model-training image in Artifact Registry
    project: str
    bucket: str  # holds the data folder and the pipeline's own files
    location: str = "us"  # where Gemini models are called and tuned
    wandb_project: str = "surveyscout"
    wandb_entity: str = ""
    wandb_secret: str = ""  # Secret Manager version with the W&B API key; empty: no tracking
    card_service: str = "surveyscout-cards"  # the Cloud Run service that deploy points at the model
    card_region: str = "us-central1"

    def environment(self) -> dict[str, str]:
        """The environment variables every step gets; the key itself is never one of them."""
        variables = {
            "DATA_DIR": f"/gcs/{self.bucket}/data",
            "GOOGLE_CLOUD_PROJECT": self.project,
            "GOOGLE_CLOUD_LOCATION": self.location,
            "GCS_BUCKET": self.bucket,
            "WANDB_PROJECT": self.wandb_project,
            "WANDB_DIR": SCRATCH,
            "CARD_SERVICE": self.card_service,
            "CARD_SERVICE_REGION": self.card_region,
        }
        if self.wandb_entity:
            variables["WANDB_ENTITY"] = self.wandb_entity
        if self.wandb_secret:
            variables["WANDB_SECRET"] = self.wandb_secret
        else:
            variables["WANDB_MODE"] = "disabled"
        return variables


def build_pipeline(settings: Settings) -> Callable:
    """Define the pipeline for one image and one project; the tuning settings stay parameters."""

    @dsl.container_component
    def label() -> dsl.ContainerSpec:
        """The teacher model writes a reference card for every paper that has none yet."""
        return dsl.ContainerSpec(image=settings.image, command=COMMAND, args=["label"])

    @dsl.container_component
    def build() -> dsl.ContainerSpec:
        """Join papers and teacher cards and write the train, validation and test files."""
        return dsl.ContainerSpec(image=settings.image, command=COMMAND, args=["build"])

    @dsl.container_component
    def tune(epochs: int, adapter_size: int, learning_rate_multiplier: float) -> dsl.ContainerSpec:
        """Run the supervised tuning job on Vertex AI, wait for it and log it to W&B."""
        return dsl.ContainerSpec(
            image=settings.image,
            command=COMMAND,
            args=[
                "tune",
                "--epochs", epochs,
                "--adapter-size", adapter_size,
                "--learning-rate-multiplier", learning_rate_multiplier,
            ],
        )  # fmt: skip

    @dsl.container_component
    def evaluate() -> dsl.ContainerSpec:
        """Score the heuristic, the base, the production and the tuned model on the test papers."""
        return dsl.ContainerSpec(image=settings.image, command=COMMAND, args=["evaluate"])

    @dsl.container_component
    def validate() -> dsl.ContainerSpec:
        """The quality gate: fail the run unless the tuned model meets every threshold."""
        return dsl.ContainerSpec(image=settings.image, command=COMMAND, args=["validate"])

    @dsl.container_component
    def deploy() -> dsl.ContainerSpec:
        """Point the card API at the validated model and record it as the model in production."""
        return dsl.ContainerSpec(image=settings.image, command=COMMAND, args=["deploy"])

    @dsl.pipeline(
        name=PIPELINE_NAME,
        description="Distil SurveyScout's paper-card writer: label, build, tune, evaluate, "
        "validate, deploy",
    )
    def card_tuning(
        epochs: int = 3, adapter_size: int = 4, learning_rate_multiplier: float = 1.0
    ) -> None:
        """The six steps in order; each starts when the one before it has succeeded."""
        steps = [
            label(),
            build(),
            tune(
                epochs=epochs,
                adapter_size=adapter_size,
                learning_rate_multiplier=learning_rate_multiplier,
            ),
            evaluate(),
            validate(),
            deploy(),
        ]
        for position, step in enumerate(steps):
            # A step reads and writes the shared data folder, so a cached result would be wrong
            step.set_caching_options(False)
            for name, value in settings.environment().items():
                step.set_env_variable(name, value)
            if position:
                step.after(steps[position - 1])

    return card_tuning
