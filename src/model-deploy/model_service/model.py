"""Versioned logistic model and the feature contract shared with the trainer."""

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from model_service.schemas import PredictionInstance

TOKEN = re.compile(r"[a-z0-9]+")
FEATURE_NAMES = (
    "retrieval_similarity",
    "query_title_overlap",
    "query_snippet_overlap",
    "topic_title_overlap",
    "topic_snippet_overlap",
    "year_recency",
)


def _tokens(text: str) -> set[str]:
    """Return lowercase alphanumeric tokens."""
    return set(TOKEN.findall(text.lower()))


def _coverage(needle: set[str], haystack: set[str]) -> float:
    """Fraction of query tokens covered by a paper field."""
    return len(needle & haystack) / len(needle) if needle else 0.0


def features(instance: PredictionInstance) -> dict[str, float]:
    """Build stable, bounded features for one paper/subtopic pair."""
    query = _tokens(instance.question)
    topic = _tokens(instance.subtopic or "")
    title = _tokens(instance.paper.title)
    snippet = _tokens(instance.paper.snippet)
    year = instance.paper.year or 2000
    return {
        "retrieval_similarity": min(1.0, max(0.0, instance.paper.similarity)),
        "query_title_overlap": _coverage(query, title),
        "query_snippet_overlap": _coverage(query, snippet),
        "topic_title_overlap": _coverage(topic, title),
        "topic_snippet_overlap": _coverage(topic, snippet),
        "year_recency": min(1.0, max(0.0, (year - 2000) / 30)),
    }


@dataclass(frozen=True)
class LogisticModel:
    """A small artifact that Vertex training can replace without changing serving code."""

    version: str
    coefficients: dict[str, float]
    intercept: float
    threshold: float

    @classmethod
    def load(cls, path: Path) -> "LogisticModel":
        """Load and validate one JSON model artifact."""
        document = json.loads(path.read_text(encoding="utf-8"))
        coefficients = {str(k): float(v) for k, v in document["coefficients"].items()}
        if tuple(coefficients) != FEATURE_NAMES:
            raise ValueError(f"Expected features {FEATURE_NAMES}, got {tuple(coefficients)}")
        threshold = float(document.get("threshold", 0.5))
        if not 0 <= threshold <= 1:
            raise ValueError("threshold must be in [0, 1]")
        return cls(
            version=str(document["version"]),
            coefficients=coefficients,
            intercept=float(document["intercept"]),
            threshold=threshold,
        )

    def predict(self, instance: PredictionInstance) -> tuple[float, dict[str, float]]:
        """Return the logistic probability and the features used to calculate it."""
        values = features(instance)
        score = self.intercept + sum(
            self.coefficients[name] * values[name] for name in FEATURE_NAMES
        )
        probability = 1 / (1 + math.exp(-max(-30.0, min(30.0, score))))
        return probability, values
