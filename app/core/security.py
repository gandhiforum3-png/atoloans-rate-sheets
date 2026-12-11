"""
Every rate sheet route takes a service token (auth plan step 4): a 5-minute access
token that Hydra issued to the calling service (client credentials) for this
service's audience ("atoloans-rate-sheets"), carrying the route's scope. Checked
with atoloans-auth-client: a person's token never passes for a service token.

Caller here: atoloan-backend (client "atoloan-api"), for its /ratesheetuploader
(ratesheets:parse) and /update (ratesheets:ingest) pass-throughs. /pipeline needs both.
Without AUTH_ISSUER every route answers 503: nothing can be checked.
"""
import logging
from functools import lru_cache

from atoloans_auth_client import Principal, TokenVerifier
from atoloans_auth_client.fastapi import Authenticated
from fastapi import HTTPException, Request

from app.core.config import get_settings

logger = logging.getLogger(__name__)

AUDIENCE = "atoloans-rate-sheets"
BACKEND = "atoloan-api"


@lru_cache
def _verifier_for(issuer: str, audience: str, jwks_url: str) -> TokenVerifier:
    return TokenVerifier(issuer=issuer, audience=audience, jwks_url=jwks_url or None)


def verifier() -> TokenVerifier:
    settings = get_settings()
    if not settings.auth_issuer:
        logger.error("AUTH_ISSUER is not set: service calls can't be checked")
        raise HTTPException(status_code=503, detail="sign-in check unavailable")
    return _verifier_for(settings.auth_issuer, AUDIENCE, settings.auth_jwks_url)


def require_service(*scopes: str, clients: tuple[str, ...] = (BACKEND,)):
    """Route dependency: a service token from one of `clients` carrying `scopes`
    (401 / 403 / 503 otherwise). Returns the caller's Principal."""
    scope_set, client_set = frozenset(scopes), frozenset(clients)

    async def dependency(request: Request) -> Principal:
        caller = await Authenticated(verifier(), service=True, scopes=scope_set, clients=client_set)(request)
        logger.info("service call from %s: %s %s", caller.client_id, request.method, request.url.path)
        return caller

    return dependency
