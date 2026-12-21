from fastapi.testclient import TestClient

from app.config import settings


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
