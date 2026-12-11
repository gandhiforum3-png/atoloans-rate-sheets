"""Constants and helpers shared by the test modules."""
import json
import time
import types
import uuid

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from app.models.rate_sheet import CreditUnionRateSheet

# Service tokens as Hydra issues them (auth plan step 4), signed with a fixed local
# ES256 key and checked against a fake issuer's JWKS (conftest.py)
ISSUER = "https://auth.atoloans.test"
_KEY = ec.derive_private_key(0x7A7E_5EE7, ec.SECP256R1())
_JWK = {**json.loads(jwt.algorithms.ECAlgorithm.to_jwk(_KEY.public_key())), "kid": "svc", "alg": "ES256", "use": "sig"}


def jwks_transport() -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, json={"keys": [_JWK]}))


def service_token(*scopes, client="atoloan-api", aud="atoloans-rate-sheets", **overrides) -> str:
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": [aud], "sub": client, "client_id": client, "scp": list(scopes),
              "iat": now, "nbf": now, "exp": now + 3600, "jti": uuid.uuid4().hex, **overrides}
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, _KEY, algorithm="ES256", headers={"kid": "svc"})


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# atoloan-backend's token, good for every route here (the real one carries one scope per call)
AUTH = bearer(service_token("ratesheets:parse", "ratesheets:ingest"))
PDF = b"%PDF-1.4 fake"
SHEET = CreditUnionRateSheet.model_validate({
    "credit_union_info": {"name": "Test CU"},
    "loan_programs": [{
        "program_name": "New < 2 Years",
        "loan_tiers": [{"tier_name": "A+", "term_options": [{"term_in_months": 60, "rate": "5.25%"}]}],
    }],
})


def claude_message(stop_reason="tool_use", parsed=SHEET, tool_input=None):
    """A final message like the real one: thinking, then a record_rate_sheet tool call
    carrying `parsed` (a CreditUnionRateSheet) or a raw `tool_input` dict. parsed=None → no tool call."""
    content = [types.SimpleNamespace(type="thinking", thinking="")]
    if tool_input is None and parsed is not None:
        tool_input = parsed.model_dump(mode="json")
    if tool_input is not None:
        content.append(types.SimpleNamespace(type="tool_use", id="toolu_test", name="record_rate_sheet", input=tool_input))
    return types.SimpleNamespace(stop_reason=stop_reason, stop_details=None, content=content, id="msg_test")
