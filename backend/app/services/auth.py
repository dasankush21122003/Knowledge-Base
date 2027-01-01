"""Optional OIDC JWT validation for production API requests."""

import re
import ssl
from functools import lru_cache

import certifi
import jwt
from jwt import PyJWKClient

from app.core.config import settings


class AuthenticationError(Exception):
    pass


@lru_cache(maxsize=4)
def _jwks_client(url: str) -> PyJWKClient:
    context = ssl.create_default_context(cafile=certifi.where())
    return PyJWKClient(url, cache_jwk_set=True, lifespan=300, timeout=5, ssl_context=context)


def oidc_tenant_from_authorization(authorization: str | None) -> str:
    if not settings.oidc_issuer or not settings.oidc_audience or not settings.oidc_jwks_url:
        raise AuthenticationError("OIDC issuer, audience, and JWKS URL must be configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("A bearer access token is required")
    token = authorization[7:].strip()
    if not token or len(token) > 16_384:
        raise AuthenticationError("Invalid bearer token")
    try:
        key = _jwks_client(settings.oidc_jwks_url).get_signing_key_from_jwt(token)
        issuers = [settings.oidc_issuer]
        # Google documents both issuer spellings for valid ID tokens.
        if settings.oidc_issuer == "https://accounts.google.com":
            issuers.append("accounts.google.com")
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=settings.oidc_audience,
            issuer=issuers,
            options={"require": ["sub", "exp", "iat", "iss", "aud"]},
            leeway=30,
        )
    except Exception as exc:
        # Return the verification category (never the token or its claims) so
        # sign-in setup errors can be distinguished from network failures.
        raise AuthenticationError(f"Bearer token verification failed ({type(exc).__name__})") from exc
    tenant_id = claims.get(settings.oidc_tenant_claim)
    if not isinstance(tenant_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", tenant_id):
        raise AuthenticationError("Verified token does not contain a valid organization claim")
    return tenant_id
