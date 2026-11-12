"""Request and response contracts for relevance inference."""

from pydantic import BaseModel, Field


class PaperInput(BaseModel):
    """Paper material and the retrieval signal already available to SurveyScout."""

    arxiv_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=1000)
    snippet: str = Field(default="", max_length=12000)
    year: int | None = Field(default=None, ge=1900, le=2100)
    similarity: float = Field(default=0.0)


class PredictionInstance(BaseModel):
    """One paper judged against a review question and optional subtopic."""

    question: str = Field(min_length=2, max_length=4000)
    subtopic: str | None = Field(default=None, max_length=2000)
    paper: PaperInput


class PredictRequest(BaseModel):
    """A bounded inference batch."""

    instances: list[PredictionInstance] = Field(min_length=1, max_length=64)


class Prediction(BaseModel):
    """One ordered model output."""

    arxiv_id: str
    probability: float = Field(ge=0, le=1)
    label: str


class PredictResponse(BaseModel):
    """Batch output with its immutable model version."""

    model_version: str
    predictions: list[Prediction]
