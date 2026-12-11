import types

import pytest

from app.core.config import get_settings
from app.services import parser
from support import ISSUER, claude_message, jwks_transport


@pytest.fixture(autouse=True)
def _service_tokens(monkeypatch):
    """Service tokens checked against the test issuer's keys (support.py)."""
    from atoloans_auth_client import TokenVerifier

    from app.core import security

    monkeypatch.setattr(get_settings(), "auth_issuer", ISSUER)
    monkeypatch.setattr(get_settings(), "auth_jwks_url", "")
    verifiers = {}

    def verifier_for(issuer, audience, jwks_url):
        if (issuer, audience) not in verifiers:
            verifiers[(issuer, audience)] = TokenVerifier(issuer=issuer, audience=audience, transport=jwks_transport())
        return verifiers[(issuer, audience)]

    monkeypatch.setattr(security, "_verifier_for", verifier_for)


@pytest.fixture
def stub_claude(monkeypatch):
    """Returns (set_message, sent_kwargs).

    set_message(m) makes every call answer m; set_message([m1, m2]) answers call by call (an
    Exception in the list is raised while streaming, like the SDK's JSON error). sent_kwargs
    holds the last request; sent_kwargs["calls"] lists every request's messages."""
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "sk-ant-test")
    state = {"replies": [claude_message()], "sent": {}}
    calls: list = []

    class FakeStream:
        def __init__(self, reply):
            self.reply = reply

        async def __aenter__(self):
            if isinstance(self.reply, Exception):
                raise self.reply
            return self

        async def __aexit__(self, *exc):
            return False

        async def get_final_message(self):
            return self.reply

    class FakeClient:
        def __init__(self, **_):
            self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(stream=self._stream))

        def _stream(self, **kwargs):
            state["sent"].update(kwargs)
            calls.append(list(kwargs["messages"]))
            replies = state["replies"]
            return FakeStream(replies.pop(0) if len(replies) > 1 else replies[0])

    def set_message(m):
        state["replies"] = list(m) if isinstance(m, list) else [m]

    state["sent"]["calls"] = calls
    monkeypatch.setattr(parser.anthropic, "AsyncAnthropic", FakeClient)
    return set_message, state["sent"]


@pytest.fixture
def fake_ingest(monkeypatch):
    """Replace the DB write with a recorder: no Postgres needed. Returns the list of ingested sheets."""
    from contextlib import asynccontextmanager

    from app.api import rate_sheets
    from app.db import get_conn
    from app.main import app

    calls: list = []

    async def _ingest(_conn, sheet):
        calls.append(sheet)
        return {"bank_id": 42, "rate_policy_items_count": 3, "loan_program_items_count": 7}

    @asynccontextmanager
    async def _begin():
        yield object()

    async def _conn():
        yield object()

    monkeypatch.setattr(rate_sheets, "ingest_rate_sheet", _ingest)
    monkeypatch.setattr(rate_sheets, "get_engine", lambda: types.SimpleNamespace(begin=_begin))
    app.dependency_overrides[get_conn] = _conn
    yield calls
    app.dependency_overrides.pop(get_conn, None)
