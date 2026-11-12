"""The serving artifact, feature boundaries and ordered HTTP contract stay compatible."""

import importlib
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from model_service.model import FEATURE_NAMES, LogisticModel, features
from model_service.schemas import PredictionInstance

ARTIFACT = Path(__file__).resolve().parents[1] / "model/model.json"


def instance(**paper):
    return PredictionInstance(
        question="Memory retrieval",
        subtopic="Evidence",
        paper={
            "arxiv_id": "1",
            "title": "Memory evidence",
            "snippet": "Retrieval evidence",
            **paper,
        },
    )


def test_feature_boundaries_and_artifact(tmp_path):
    values = features(instance(similarity=9, year=2090))
    assert values == dict(zip(FEATURE_NAMES, [1, 0.5, 0.5, 1, 1, 1], strict=True))
    assert features(instance(similarity=-1, year=1900))["retrieval_similarity"] == 0
    assert features(instance())["year_recency"] == 0
    empty = PredictionInstance(question="??", paper={"arxiv_id": "1", "title": "Title"})
    assert features(empty)["query_title_overlap"] == 0
    model = LogisticModel.load(ARTIFACT)
    probability, values = model.predict(instance())
    assert 0 < probability < 1
    assert set(values) == set(FEATURE_NAMES)
    document = json.loads(ARTIFACT.read_text())
    path = tmp_path / "invalid.json"
    document["threshold"] = 2
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="threshold"):
        LogisticModel.load(path)
    document["coefficients"].pop(FEATURE_NAMES[0])
    path.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="Expected features"):
        LogisticModel.load(path)


def test_http_batch_contract(monkeypatch, capsys):
    monkeypatch.setenv("MODEL_PATH", str(ARTIFACT))
    service = importlib.import_module("model_service.service")
    with TestClient(service.create_app(ARTIFACT)) as client:
        assert client.get("/health").json()["status"] == "ok"
        assert client.get("/model-info").json()["features"] == list(FEATURE_NAMES)
        rows = [instance(arxiv_id=str(i)).model_dump() for i in range(64)]
        response = client.post(
            "/predict", json={"instances": rows}, headers={"x-request-id": "test-request"}
        )
        assert response.status_code == 200
        assert response.headers["x-request-id"] == "test-request"
        assert [p["arxiv_id"] for p in response.json()["predictions"]] == [
            str(i) for i in range(64)
        ]
        for batch in [[], rows + rows[:1]]:
            assert client.post("/predict", json={"instances": batch}).status_code == 422
        assert "Memory evidence" not in capsys.readouterr().out
    from model_service.__main__ import main

    launch = Mock()
    monkeypatch.setattr("uvicorn.run", launch)
    main()
    assert launch.called
