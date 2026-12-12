import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from support import bearer, service_token

client = TestClient(app)
ROUTES = [("post", "/rate-sheets/parse"), ("post", "/rate-sheets/ingest"), ("post", "/rate-sheets/pipeline")]


@pytest.mark.parametrize("method,path", ROUTES)
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"X-Service-Token": "an old shared token"}])
def test_routes_require_a_service_token(method, path, headers):
    assert getattr(client, method)(path, headers=headers).status_code == 401


@pytest.mark.parametrize("method,path", ROUTES)
def test_routes_fail_closed_without_an_issuer(method, path, monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_issuer", "")
    assert getattr(client, method)(path, headers=bearer(service_token("ratesheets:parse", "ratesheets:ingest"))).status_code == 503


def test_health_is_public():
    assert client.get("/health").json() == {"status": "ok"}


def test_docs_are_off_by_default():
    from app.core.config import Settings

    assert Settings.model_fields["enable_docs"].default is False
