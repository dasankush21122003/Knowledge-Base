"""LinkedIn OAuth connection and limited OpenID Connect profile access."""

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import RedirectResponse

from app.core.config import settings
from app.services.gmail import _cipher
from app.services.store import connect

router = APIRouter(prefix="/api/v1/connectors/linkedin", tags=["connectors"])
SCOPES = "openid profile email"


def _tenant(value: str | None) -> str:
    value = (value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise HTTPException(400, "X-Tenant-ID may contain only letters, numbers, underscores, and hyphens")
    return value


def _configured() -> bool:
    if not (settings.linkedin_client_id and settings.linkedin_client_secret and settings.gmail_token_encryption_key):
        return False
    try:
        _cipher()
        return True
    except HTTPException:
        return False


def _connection(tenant_id: str):
    with connect() as db:
        return db.execute("SELECT member_id,name,email,token_ciphertext,expires_at FROM linkedin_connections WHERE tenant_id=?", (tenant_id,)).fetchone()


def linkedin_status(tenant_id: str) -> dict:
    row = _connection(tenant_id)
    return {"configured": _configured(), "connected": row is not None, "name": row["name"] if row else None, "email": row["email"] if row else None}


def _state(tenant_id: str) -> str:
    message = f"linkedin:{tenant_id}:{int(time.time())}".encode()
    signature = hmac.new(settings.gmail_token_encryption_key.encode(), message, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(message + b":" + signature).decode().rstrip("=")


def _verify_state(value: str) -> str:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        message, signature = raw.rsplit(b":", 1)
        expected = hmac.new(settings.gmail_token_encryption_key.encode(), message, hashlib.sha256).digest()
        provider, tenant_bytes, issued_bytes = message.decode().split(":", 2)
        issued = int(issued_bytes)
        if provider != "linkedin" or not hmac.compare_digest(signature, expected) or time.time() - issued > 600 or issued > time.time():
            raise ValueError("invalid state")
        return _tenant(tenant_bytes.decode())
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise HTTPException(400, "Invalid or expired LinkedIn authorization state") from exc


@router.get("/status")
def status(x_tenant_id: str | None = Header(default=None)):
    return linkedin_status(_tenant(x_tenant_id))


@router.post("/connect")
def connect_linkedin(x_tenant_id: str | None = Header(default=None)):
    tenant_id = _tenant(x_tenant_id)
    if not _configured():
        raise HTTPException(503, "Set LINKEDIN_CLIENT_ID and LINKEDIN_CLIENT_SECRET and configure GMAIL_TOKEN_ENCRYPTION_KEY in the backend .env")
    params = {
        "response_type": "code",
        "client_id": settings.linkedin_client_id,
        "redirect_uri": settings.linkedin_redirect_uri,
        "state": _state(tenant_id),
        "scope": SCOPES,
    }
    return {"authorization_url": "https://www.linkedin.com/oauth/v2/authorization?" + urlencode(params)}


@router.get("/callback")
async def callback(code: str = "", state: str = "", error: str = ""):
    destination = settings.linkedin_frontend_url.rstrip("/")
    if error:
        return RedirectResponse(destination + "?linkedin=denied")
    tenant_id = _verify_state(state)
    if not code:
        return RedirectResponse(destination + "?linkedin=error")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5)) as client:
            response = await client.post(
                "https://www.linkedin.com/oauth/v2/accessToken",
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": settings.linkedin_redirect_uri,
                    "client_id": settings.linkedin_client_id,
                    "client_secret": settings.linkedin_client_secret,
                },
            )
            if response.is_error:
                return RedirectResponse(destination + "?linkedin=error")
            tokens = response.json()
            access_token = tokens.get("access_token", "")
            if not access_token:
                return RedirectResponse(destination + "?linkedin=error")
            profile_response = await client.get("https://api.linkedin.com/v2/userinfo", headers={"Authorization": f"Bearer {access_token}"})
            if profile_response.is_error:
                return RedirectResponse(destination + "?linkedin=error")
            profile = profile_response.json()
    except (httpx.HTTPError, ValueError):
        return RedirectResponse(destination + "?linkedin=error")
    tokens["expires_at"] = int(time.time()) + int(tokens.get("expires_in", 3600))
    ciphertext = _cipher().encrypt(json.dumps(tokens).encode()).decode()
    with connect() as db:
        db.execute(
            "INSERT INTO linkedin_connections (tenant_id,member_id,name,email,token_ciphertext,expires_at,updated_at) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(tenant_id) DO UPDATE SET member_id=excluded.member_id,name=excluded.name,email=excluded.email,token_ciphertext=excluded.token_ciphertext,expires_at=excluded.expires_at,updated_at=excluded.updated_at",
            (tenant_id, str(profile.get("sub", "")), str(profile.get("name", ""))[:200], str(profile.get("email", ""))[:254], ciphertext, tokens["expires_at"], datetime.now(timezone.utc).isoformat()),
        )
    return RedirectResponse(destination + "?" + urlencode({"linkedin": "connected", "tenant": tenant_id}))


@router.delete("")
def disconnect_linkedin(x_tenant_id: str | None = Header(default=None)):
    tenant_id = _tenant(x_tenant_id)
    with connect() as db:
        db.execute("DELETE FROM linkedin_connections WHERE tenant_id=?", (tenant_id,))
    return {"disconnected": True}


@router.get("/profile")
async def profile(x_tenant_id: str | None = Header(default=None)):
    return await get_linkedin_profile(_tenant(x_tenant_id))


async def get_linkedin_profile(tenant_id: str) -> dict:
    row = _connection(tenant_id)
    if not row:
        raise HTTPException(409, "Connect LinkedIn before requesting profile details")
    try:
        tokens = json.loads(_cipher().decrypt(row["token_ciphertext"].encode()))
    except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(503, "Stored LinkedIn credentials could not be decrypted; reconnect LinkedIn") from exc
    access_token = tokens.get("access_token", "")
    if not access_token or int(row["expires_at"] or 0) <= int(time.time()):
        raise HTTPException(409, "LinkedIn authorization expired; reconnect LinkedIn")
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5)) as client:
        response = await client.get("https://api.linkedin.com/v2/userinfo", headers={"Authorization": f"Bearer {access_token}"})
    if response.is_error:
        raise HTTPException(502, "LinkedIn profile lookup failed")
    profile = response.json()
    return {key: profile.get(key) for key in ("name", "given_name", "family_name", "email", "picture", "locale") if profile.get(key)}
