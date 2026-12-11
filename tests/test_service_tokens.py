"""
Per-caller service tokens (auth plan step 1): atoloan-backend has its own token
here, and the old shared SERVICE_TOKEN keeps working, with a warning, until it's
switched off.
"""
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app

BACKEND_TOKEN = "backend-to-rate-sheets"
SHEET = {"credit_union_info": {"name": "Test CU"}}


@pytest.fixture
def own_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "token_from_backend", BACKEND_TOKEN)


def _ingest(token):
    return TestClient(app).post("/rate-sheets/ingest", json=SHEET, headers={"X-Service-Token": token})


def test_backend_token_is_accepted_and_logged(own_token, fake_ingest, caplog):
    with caplog.at_level(logging.INFO, logger="app.core.security"):
        assert _ingest(BACKEND_TOKEN).status_code == 200
    assert "service call from backend: POST /rate-sheets/ingest" in caplog.text
    assert BACKEND_TOKEN not in caplog.text


def test_shared_token_still_works_with_a_warning(own_token, fake_ingest, caplog):
    with caplog.at_level(logging.INFO, logger="app.core.security"):
        assert _ingest("test-service-token").status_code == 200
    assert any(r.levelno == logging.WARNING and "shared SERVICE_TOKEN" in r.getMessage() for r in caplog.records)


def test_shared_token_refused_after_switch_over(own_token, fake_ingest, monkeypatch):
    monkeypatch.setattr(get_settings(), "accept_shared_service_token", False)
    assert _ingest("test-service-token").status_code == 401
    assert _ingest(BACKEND_TOKEN).status_code == 200
    assert len(fake_ingest) == 1


def test_non_ascii_token_is_refused_not_an_error(own_token):
    resp = TestClient(app).post("/rate-sheets/ingest", json=SHEET, headers={"X-Service-Token": "\u00fcn\u00efcode".encode()})
    assert resp.status_code == 401
