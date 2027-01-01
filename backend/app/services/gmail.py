"""OAuth and narrowly scoped Gmail search/draft operations."""

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from html.parser import HTMLParser
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.core.config import settings
from app.services.store import connect

router = APIRouter(prefix="/api/v1/connectors/gmail", tags=["connectors"])
GMAIL_SCOPES = "openid email https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.compose"


def _tenant(value: str | None) -> str:
    value = (value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value):
        raise HTTPException(400, "X-Tenant-ID may contain only letters, numbers, underscores, and hyphens")
    return value


def _configured() -> bool:
    return bool(settings.gmail_client_id and settings.gmail_client_secret and settings.gmail_token_encryption_key)


def _cipher() -> Fernet:
    if not settings.gmail_token_encryption_key:
        raise HTTPException(503, "Set GMAIL_TOKEN_ENCRYPTION_KEY before connecting Gmail")
    try:
        return Fernet(settings.gmail_token_encryption_key.encode())
    except Exception as exc:
        raise HTTPException(503, "GMAIL_TOKEN_ENCRYPTION_KEY must be a valid Fernet key") from exc


def _state(tenant_id: str) -> str:
    issued_at = int(time.time())
    message = f"{tenant_id}:{issued_at}".encode()
    signature = hmac.new(settings.gmail_token_encryption_key.encode(), message, hashlib.sha256).hexdigest().encode()
    return base64.urlsafe_b64encode(message + b":" + signature).decode().rstrip("=")


def _verify_state(value: str) -> str:
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        tenant_bytes, issued_bytes, signature = raw.rsplit(b":", 2)
        message = tenant_bytes + b":" + issued_bytes
        expected = hmac.new(settings.gmail_token_encryption_key.encode(), message, hashlib.sha256).hexdigest().encode()
        issued_at = int(issued_bytes)
        tenant_id = tenant_bytes.decode()
        if not hmac.compare_digest(signature, expected) or time.time() - issued_at > 600 or time.time() < issued_at:
            raise ValueError("expired state")
        return _tenant(tenant_id)
    except (ValueError, TypeError, UnicodeDecodeError) as exc:
        raise HTTPException(400, "Invalid or expired Gmail authorization state") from exc


def _connection(tenant_id: str):
    with connect() as db:
        return db.execute("SELECT email,token_ciphertext FROM gmail_connections WHERE tenant_id=?", (tenant_id,)).fetchone()


def gmail_status(tenant_id: str) -> dict:
    row = _connection(tenant_id)
    return {
        "configured": _configured(),
        "connected": row is not None,
        "email": row["email"] if row else None,
    }


@router.get("/status")
def status(x_tenant_id: str | None = Header(default=None)):
    return gmail_status(_tenant(x_tenant_id))


@router.post("/connect")
def connect_gmail(x_tenant_id: str | None = Header(default=None)):
    tenant_id = _tenant(x_tenant_id)
    if not settings.gmail_client_id or not settings.gmail_client_secret:
        raise HTTPException(503, "Configure GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET in .env first")
    if not settings.gmail_token_encryption_key:
        raise HTTPException(503, "Configure GMAIL_TOKEN_ENCRYPTION_KEY in .env first")
    _cipher()
    params = {
        "client_id": settings.gmail_client_id,
        "redirect_uri": settings.gmail_redirect_uri,
        "response_type": "code",
        "scope": GMAIL_SCOPES,
        "access_type": "offline",
        "prompt": "consent",
        "state": _state(tenant_id),
    }
    return {"authorization_url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)}


@router.get("/callback")
async def callback(code: str = "", state: str = "", error: str = ""):
    destination = settings.gmail_frontend_url.rstrip("/")
    if error:
        return RedirectResponse(destination + "?gmail=denied")
    tenant_id = _verify_state(state)
    if not code:
        return RedirectResponse(destination + "?gmail=error")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=5)) as client:
            response = await client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": settings.gmail_client_id,
                    "client_secret": settings.gmail_client_secret,
                    "redirect_uri": settings.gmail_redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if response.is_error:
                return RedirectResponse(destination + "?gmail=error")
            tokens = response.json()
            profile = await client.get(
                "https://gmail.googleapis.com/gmail/v1/users/me/profile",
                headers={"Authorization": f"Bearer {tokens.get('access_token', '')}"},
            )
            if profile.is_error or not tokens.get("access_token"):
                return RedirectResponse(destination + "?gmail=error")
            email = profile.json().get("emailAddress", "")
    except (httpx.HTTPError, ValueError):
        return RedirectResponse(destination + "?gmail=error")
    existing = _connection(tenant_id)
    old_tokens = {}
    if existing:
        try:
            old_tokens = json.loads(_cipher().decrypt(existing["token_ciphertext"].encode()))
        except (InvalidToken, ValueError, json.JSONDecodeError):
            old_tokens = {}
    if not tokens.get("refresh_token") and old_tokens.get("refresh_token"):
        tokens["refresh_token"] = old_tokens["refresh_token"]
    if not tokens.get("refresh_token"):
        return RedirectResponse(destination + "?gmail=error")
    tokens["expires_at"] = int(time.time()) + int(tokens.get("expires_in", 3600))
    ciphertext = _cipher().encrypt(json.dumps(tokens).encode()).decode()
    with connect() as db:
        db.execute(
            "INSERT INTO gmail_connections (tenant_id,email,token_ciphertext,updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(tenant_id) DO UPDATE SET email=excluded.email,token_ciphertext=excluded.token_ciphertext,updated_at=excluded.updated_at",
            (tenant_id, email, ciphertext, datetime.now(timezone.utc).isoformat()),
        )
    return RedirectResponse(destination + "?" + urlencode({"gmail": "connected", "tenant": tenant_id}))


@router.delete("")
async def disconnect_gmail(x_tenant_id: str | None = Header(default=None)):
    tenant_id = _tenant(x_tenant_id)
    row = _connection(tenant_id)
    revoke_token = ""
    if row:
        try:
            tokens = json.loads(_cipher().decrypt(row["token_ciphertext"].encode()))
            revoke_token = tokens.get("refresh_token", "") or tokens.get("access_token", "")
        except (InvalidToken, ValueError, json.JSONDecodeError):
            pass
    with connect() as db:
        db.execute("DELETE FROM gmail_connections WHERE tenant_id=?", (tenant_id,))
    revoked = False
    if revoke_token:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=3)) as client:
                response = await client.post("https://oauth2.googleapis.com/revoke", data={"token": revoke_token})
                revoked = response.is_success
        except httpx.HTTPError:
            pass
    return {"disconnected": True, "revoked": revoked}


async def _access_token(client: httpx.AsyncClient, tenant_id: str) -> str:
    row = _connection(tenant_id)
    if not row:
        raise HTTPException(409, "Connect Gmail before using mailbox tools")
    try:
        tokens = json.loads(_cipher().decrypt(row["token_ciphertext"].encode()))
    except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(503, "Stored Gmail credentials could not be decrypted; reconnect Gmail") from exc
    if int(tokens.get("expires_at", 0)) > int(time.time()) + 60:
        return tokens["access_token"]
    response = await client.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": settings.gmail_client_id,
            "client_secret": settings.gmail_client_secret,
            "refresh_token": tokens.get("refresh_token", ""),
            "grant_type": "refresh_token",
        },
    )
    if response.is_error:
        raise HTTPException(503, "Gmail authorization expired; reconnect Gmail")
    refreshed = response.json()
    tokens["access_token"] = refreshed["access_token"]
    tokens["expires_at"] = int(time.time()) + int(refreshed.get("expires_in", 3600))
    with connect() as db:
        db.execute(
            "UPDATE gmail_connections SET token_ciphertext=?,updated_at=? WHERE tenant_id=?",
            (_cipher().encrypt(json.dumps(tokens).encode()).decode(), datetime.now(timezone.utc).isoformat(), tenant_id),
        )
    return tokens["access_token"]


class _TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str):
        if data.strip():
            self.parts.append(data.strip())


def _decode_body(payload: dict) -> str:
    mime = payload.get("mimeType", "")
    body_data = payload.get("body", {}).get("data")
    if body_data:
        try:
            text = base64.urlsafe_b64decode(body_data + "=" * (-len(body_data) % 4)).decode("utf-8", "replace")
        except (ValueError, UnicodeDecodeError):
            text = ""
        if mime == "text/html":
            parser = _TextOnly()
            parser.feed(text)
            return " ".join(parser.parts)
        if mime == "text/plain":
            return text
    for part in payload.get("parts", []):
        text = _decode_body(part)
        if text:
            return text
    return ""


async def search_gmail(tenant_id: str, query: str, max_results: int = 5) -> list[dict]:
    query = query.strip()[:300]
    if not query:
        return []
    max_results = max(1, min(max_results, 10))
    async with httpx.AsyncClient(timeout=httpx.Timeout(25, connect=6)) as client:
        token = await _access_token(client, tenant_id)
        headers = {"Authorization": f"Bearer {token}"}
        listed = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers=headers,
            params={"q": query, "maxResults": max_results},
        )
        if listed.is_error:
            raise HTTPException(502, "Gmail search failed")
        results = []
        for item in listed.json().get("messages", [])[:5]:
            message = await client.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{item['id']}",
                headers=headers,
                params={"format": "full"},
            )
            if message.is_error:
                continue
            data = message.json()
            headers_by_name = {h.get("name", "").lower(): h.get("value", "") for h in data.get("payload", {}).get("headers", [])}
            results.append(
                {
                    "id": data.get("id", ""),
                    "internal_date": int(data.get("internalDate", 0) or 0),
                    "from": headers_by_name.get("from", ""),
                    "to": headers_by_name.get("to", ""),
                    "subject": headers_by_name.get("subject", "(no subject)"),
                    "date": headers_by_name.get("date", ""),
                    "snippet": data.get("snippet", "")[:300],
                    "text": _decode_body(data.get("payload", {}))[:3000],
                }
            )
        results.sort(key=lambda item: item["internal_date"], reverse=True)
        return results[:max_results]


class DraftRequest(BaseModel):
    to: str = Field(min_length=3, max_length=254)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=8000)


async def create_gmail_draft(tenant_id: str, to: str, subject: str, body: str) -> dict:
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", to.strip()):
        raise HTTPException(400, "Draft recipient must be a single valid email address")
    message = EmailMessage()
    message["To"] = to.strip()
    message["Subject"] = subject.strip()[:200]
    message.set_content(body[:8000])
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode().rstrip("=")
    async with httpx.AsyncClient(timeout=httpx.Timeout(25, connect=6)) as client:
        token = await _access_token(client, tenant_id)
        response = await client.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": {"raw": raw}},
        )
        if response.is_error:
            raise HTTPException(502, "Gmail could not create the draft")
        return {"draft_id": response.json().get("id", ""), "to": to.strip(), "subject": subject.strip()[:200]}


async def list_gmail_drafts(tenant_id: str) -> list[dict]:
    """Return minimal identifying fields so an explicitly approved existing draft can be selected."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(25, connect=6)) as client:
        token = await _access_token(client, tenant_id)
        headers = {"Authorization": f"Bearer {token}"}
        listed = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts",
            headers=headers,
            params={"maxResults": 10},
        )
        if listed.is_error:
            raise HTTPException(502, "Gmail drafts could not be listed")
        drafts = []
        for item in listed.json().get("drafts", [])[:10]:
            response = await client.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/drafts/{item['id']}",
                headers=headers,
                params={"format": "full"},
            )
            if response.is_error:
                continue
            data = response.json()
            headers_by_name = {
                entry.get("name", "").lower(): entry.get("value", "")
                for entry in data.get("message", {}).get("payload", {}).get("headers", [])
            }
            drafts.append({
                "draft_id": data.get("id", item.get("id", "")),
                "to": headers_by_name.get("to", ""),
                "subject": headers_by_name.get("subject", "(no subject)"),
            })
        return drafts


async def send_gmail_draft(tenant_id: str, draft_id: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", draft_id):
        raise HTTPException(400, "Invalid Gmail draft ID")
    async with httpx.AsyncClient(timeout=httpx.Timeout(25, connect=6)) as client:
        token = await _access_token(client, tenant_id)
        response = await client.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/drafts/send",
            headers={"Authorization": f"Bearer {token}"},
            json={"id": draft_id},
        )
        if response.status_code == 404:
            raise HTTPException(409, "This Gmail draft no longer exists. It may already have been sent or deleted.")
        if response.status_code in (401, 403):
            raise HTTPException(403, "Gmail did not authorize sending this draft. Reconnect Gmail and grant the requested compose permission.")
        if response.is_error:
            raise HTTPException(502, "Gmail could not send the reviewed draft")
        data = response.json()
        return {"message_id": data.get("id", ""), "thread_id": data.get("threadId", "")}


@router.post("/drafts")
async def create_draft(body: DraftRequest, x_tenant_id: str | None = Header(default=None)):
    result = await create_gmail_draft(_tenant(x_tenant_id), body.to, body.subject, body.body)
    return {"created": True, **result}


class SendDraftRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)


@router.post("/drafts/{draft_id}/send")
async def send_draft(draft_id: str, body: SendDraftRequest, x_tenant_id: str | None = Header(default=None)):
    tenant_id = _tenant(x_tenant_id)
    with connect() as db:
        row = db.execute(
            "SELECT m.id,m.sources FROM messages m JOIN conversations c ON c.id=m.conversation_id "
            "WHERE c.id=? AND c.tenant_id=? AND m.role='assistant' ORDER BY m.created_at DESC",
            (body.conversation_id, tenant_id),
        ).fetchall()
    matched = None
    matched_sources = None
    for message in row:
        try:
            source_items = json.loads(message["sources"] or "[]")
        except (TypeError, ValueError):
            continue
        for source in source_items:
            pending = source.get("pending_email")
            if pending and pending.get("draft_id") == draft_id:
                matched = message["id"]
                matched_sources = source_items
                break
        if matched:
            break
    if not matched:
        raise HTTPException(404, "No pending send confirmation for this Gmail draft was found in this conversation")

    result = await send_gmail_draft(tenant_id, draft_id)
    for source in matched_sources:
        pending = source.get("pending_email")
        if pending and pending.get("draft_id") == draft_id:
            source.pop("pending_email", None)
            source["email_sent"] = True
            source["text"] = f"Email sent to {pending.get('to', 'recipient')} with subject ‘{pending.get('subject', '')}’."
            break
    with connect() as db:
        db.execute("UPDATE messages SET sources=? WHERE id=?", (json.dumps(matched_sources, ensure_ascii=False), matched))
    return {"sent": True, **result}
