"""
Service tokens (auth plan step 4): atoloan-backend calls with Hydra's token for
this service (audience atoloans-rate-sheets), carrying the route's scope.
"""
import logging

import pytest
from fastapi.testclient import TestClient

from app.main import app
from support import PDF, bearer, service_token

SHEET = {"credit_union_info": {"name": "Test CU"}}
client = TestClient(app)


def _ingest(token):
    return client.post("/rate-sheets/ingest", json=SHEET, headers=bearer(token))


def test_backend_token_is_accepted_and_logged(fake_ingest, caplog):
    token = service_token("ratesheets:ingest")
    with caplog.at_level(logging.INFO, logger="app.core.security"):
        assert _ingest(token).status_code == 200
    assert "service call from atoloan-api: POST /rate-sheets/ingest" in caplog.text
    assert token not in caplog.text


@pytest.mark.parametrize("token", [
    service_token("ratesheets:parse"),                                       # the other route's scope
    service_token("ratesheets:ingest", client="dealer-hub"),                 # another service
    service_token("ratesheets:ingest", sub="DLR-000004", typ="dealer"),      # a person's token
])
def test_wrong_scope_caller_or_kind_is_a_403(fake_ingest, token):
    assert _ingest(token).status_code == 403
    assert not fake_ingest


@pytest.mark.parametrize("token", [service_token("ratesheets:ingest", aud="atoloans-api"), "garbage"])
def test_another_audience_or_garbage_is_a_401(fake_ingest, token):
    assert _ingest(token).status_code == 401
    assert not fake_ingest


def test_parse_needs_its_own_scope():
    files = {"file": ("cu.pdf", PDF, "application/pdf")}
    assert client.post("/rate-sheets/parse", files=files, headers=bearer(service_token("ratesheets:ingest"))).status_code == 403


def test_pipeline_needs_both_scopes():
    files = {"file": ("cu.pdf", PDF, "application/pdf")}
    assert client.post("/rate-sheets/pipeline", files=files, headers=bearer(service_token("ratesheets:parse"))).status_code == 403
