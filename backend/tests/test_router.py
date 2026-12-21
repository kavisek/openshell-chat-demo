import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.predict.service import MODEL_NAMES


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_info_reports_variant(client: TestClient) -> None:
    body = client.get("/v1/info").json()
    assert body["variant"] == settings.model_variant


def test_predict_returns_variant_and_label(client: TestClient) -> None:
    response = client.post("/v1/predict", json={"text": "I love it"})
    assert response.status_code == 200
    body = response.json()
    assert body["variant"] == settings.model_variant
    assert body["label"] == "positive"


def test_predict_rejects_empty_text(client: TestClient) -> None:
    assert client.post("/v1/predict", json={"text": ""}).status_code == 422


def test_info_reports_the_variant_model_and_pod(client: TestClient) -> None:
    body = client.get("/v1/info").json()
    assert body["model"] == MODEL_NAMES[settings.model_variant]
    assert body["hostname"]


def test_predict_reports_the_model_score_and_latency(client: TestClient) -> None:
    body = client.post("/v1/predict", json={"text": "not good"}).json()
    assert body["model"] == MODEL_NAMES[settings.model_variant]
    assert -1.0 <= body["score"] <= 1.0
    assert body["latency_ms"] >= 0
    # The two arms disagree on negation, which is what the A/B test measures.
    assert body["label"] == ("positive" if settings.model_variant == "a" else "negative")


@pytest.mark.parametrize("payload", [{}, {"text": "x" * 2001}, {"text": 5}, {"words": "hi"}])
def test_predict_rejects_invalid_requests(client: TestClient, payload: dict[str, object]) -> None:
    assert client.post("/v1/predict", json=payload).status_code == 422


def test_predict_accepts_the_longest_allowed_text(client: TestClient) -> None:
    assert client.post("/v1/predict", json={"text": "x" * 2000}).status_code == 200


@pytest.mark.parametrize("origin", ["http://localhost:9000", "http://127.0.0.1:9000"])
def test_cors_allows_the_frontend(client: TestClient, origin: str) -> None:
    response = client.options(
        "/v1/predict",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "content-type"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


def test_cors_rejects_other_origins(client: TestClient) -> None:
    response = client.get("/health", headers={"Origin": "https://example.com"})
    assert "access-control-allow-origin" not in response.headers
