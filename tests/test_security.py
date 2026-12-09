import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app

client = TestClient(app)
ROUTES = [("post", "/rate-sheets/parse"), ("post", "/rate-sheets/ingest"), ("post", "/rate-sheets/pipeline")]


@pytest.mark.parametrize("method,path", ROUTES)
@pytest.mark.parametrize("token", [None, "wrong"])
def test_routes_require_service_token(method, path, token):
    headers = {"X-Service-Token": token} if token else {}
    assert getattr(client, method)(path, headers=headers).status_code == 401


@pytest.mark.parametrize("method,path", ROUTES)
def test_routes_fail_closed_when_token_unset(method, path, monkeypatch):
    monkeypatch.setattr(get_settings(), "service_token", "")
    assert getattr(client, method)(path, headers={"X-Service-Token": ""}).status_code == 401


def test_health_is_public():
    assert client.get("/health").json() == {"status": "ok"}


def test_docs_are_off_by_default():
    from app.core.config import Settings

    assert Settings.model_fields["enable_docs"].default is False
