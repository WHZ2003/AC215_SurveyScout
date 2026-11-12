"""Serving preserves the training prompt and rejects incomplete model answers offline."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from card_service import service, writer
from card_service.__main__ import main
from surveyscout_common.cards import CARD_FIELDS, CARD_INSTRUCTIONS, NOT_STATED, CardDraft


@pytest.fixture
def model_client():
    client = Mock()
    client.models.generate_content.return_value = SimpleNamespace(
        text=json.dumps(dict.fromkeys(CARD_FIELDS, NOT_STATED)),
        usage_metadata=SimpleNamespace(
            prompt_token_count=17, candidates_token_count=11, thoughts_token_count=3
        ),
    )
    return client


def test_service_and_training_contract(model_client, capsys):
    model = writer.CardWriter("endpoint/test", model_client)
    with TestClient(service.create_app(model, "v1")) as client:
        assert client.get("/health").json() == {"status": "ok", "model_version": "v1"}
        assert client.get("/model-info").json()["fields"] == list(CARD_FIELDS)
        response = client.post(
            "/card",
            json={
                "arxiv_id": "1234.5678",
                "title": "Private title",
                "abstract": "Private abstract",
            },
            headers={"x-request-id": "test-request"},
        )
        assert response.status_code == 200
        assert response.headers["x-request-id"] == "test-request"
        assert response.json()["input_tokens"] == 17
        assert response.json()["output_tokens"] == 14
        call = model_client.models.generate_content.call_args.kwargs
        assert call["model"] == "endpoint/test"
        assert call["config"].system_instruction == CARD_INSTRUCTIONS
        assert call["config"].response_schema is CardDraft
        assert call["contents"] == "Title: Private title\n\nAbstract: Private abstract"
        assert "Private" not in capsys.readouterr().out
        assert client.post("/card", json={"title": ""}).status_code == 422


@pytest.mark.parametrize(
    "text", [None, "not JSON", "{}", json.dumps(dict.fromkeys(CARD_FIELDS, "..."))]
)
def test_invalid_card_is_a_gateway_error(model_client, text):
    model_client.models.generate_content.return_value = SimpleNamespace(text=text)
    with TestClient(service.create_app(writer.CardWriter("test", model_client))) as client:
        response = client.post("/card", json={"title": "Title", "abstract": "Abstract"})
        assert response.status_code == 502
        assert response.json()["detail"] == "The model's answer was not a card"


def test_provider_exception_is_not_exposed(model_client):
    model_client.models.generate_content.side_effect = RuntimeError("provider internal detail")
    with TestClient(service.create_app(writer.CardWriter("test", model_client))) as client:
        response = client.post("/card", json={"title": "Title", "abstract": "Abstract"})
        assert response.status_code == 502
        assert "internal" not in response.text


def test_environment_and_entrypoint(monkeypatch):
    monkeypatch.delenv("CARD_MODEL", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    with pytest.raises(RuntimeError, match="GOOGLE_CLOUD_PROJECT, CARD_MODEL"):
        service.writer_from_environment()
    client = Mock()
    monkeypatch.setattr("google.genai.Client", client)
    monkeypatch.setenv("CARD_MODEL", "endpoint/test")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-project")
    assert service.writer_from_environment().model == "endpoint/test"
    assert client.call_args.kwargs["vertexai"] is True
    launch = Mock()
    monkeypatch.setattr("uvicorn.run", launch)
    monkeypatch.setenv("PORT", "9090")
    main()
    assert launch.call_args.kwargs["port"] == 9090
