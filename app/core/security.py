"""
Service-to-service auth: every rate sheet route requires X-Service-Token.
"""
import hmac

from fastapi import Header, HTTPException

from app.core.config import get_settings


def require_service_token(x_service_token: str = Header(default="")) -> None:
    expected = get_settings().service_token
    # Fail closed: an unset token must never match an empty header.
    if not (expected and hmac.compare_digest(x_service_token, expected)):
        raise HTTPException(status_code=401, detail="not authorized")
