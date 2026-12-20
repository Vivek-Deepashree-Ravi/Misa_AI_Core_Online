"""Gmail REST/OAuth integration with narrow read and compose scopes."""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import threading
import time
from email.message import EmailMessage
from email.utils import getaddresses
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests

from ..config.settings import BASE_DIR, get_secret
from .files import _resolve

SCOPES = "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.compose"
TOKEN_PATH = BASE_DIR / "config" / "gmail_token.json"
_lock = threading.RLock()
_auth_state: str | None = None
_auth_result = {"connected": False, "error": "Authorization has not completed."}


class GmailError(RuntimeError):
    """Gmail is not configured, authorized, or reachable."""


def _redirect_uri() -> str:
    return get_secret("GOOGLE_GMAIL_REDIRECT_URI", "http://127.0.0.1:8766/gmail/oauth2callback")


def _client_id() -> str:
    value = get_secret("GOOGLE_OAUTH_CLIENT_ID")
    if not value:
        raise GmailError("Set GOOGLE_OAUTH_CLIENT_ID before connecting Gmail.")
    return value


def _write_token(token: dict) -> None:
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = TOKEN_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(token), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, TOKEN_PATH)
    os.chmod(TOKEN_PATH, 0o600)


def _read_token() -> dict:
    try:
        value = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def is_connected() -> bool:
    return bool(_read_token().get("refresh_token"))


def start_oauth() -> dict:
    """Start a local PKCE callback and return the Google consent URL."""
    global _auth_state, _auth_result
    if is_connected():
        return {"ok": True, "connected": True, "message": "Gmail is already connected."}
    client_id = _client_id()
    callback = urlparse(_redirect_uri())
    if callback.hostname not in {"localhost", "127.0.0.1"} or not callback.port:
        raise GmailError("Gmail OAuth redirect URI must use localhost and an explicit port.")
    with _lock:
        if _auth_state:
            raise GmailError("Gmail authorization is already waiting for a callback.")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        _auth_state = state
        _auth_result = {"connected": False, "error": "Waiting for Google authorization."}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            global _auth_state, _auth_result
            query = parse_qs(urlparse(self.path).query)
            if urlparse(self.path).path != callback.path or query.get("state", [""])[0] != state:
                status, message = 400, "Invalid Gmail authorization callback. Return to Misa and retry."
            else:
                try:
                    code = query.get("code", [""])[0]
                    if not code:
                        raise GmailError("Google did not return an authorization code.")
                    data = {"client_id": client_id, "code": code, "code_verifier": verifier,
                            "grant_type": "authorization_code", "redirect_uri": _redirect_uri()}
                    client_secret = get_secret("GOOGLE_OAUTH_CLIENT_SECRET")
                    if client_secret:
                        data["client_secret"] = client_secret
                    response = requests.post("https://oauth2.googleapis.com/token", data=data,
                                             timeout=20, allow_redirects=False)
                    if 300 <= response.status_code < 400:
                        raise GmailError("Google OAuth returned an unexpected redirect.")
                    response.raise_for_status()
                    token = response.json()
                    if not token.get("refresh_token"):
                        raise GmailError("Google did not return a refresh token; revoke Misa's access and reconnect.")
                    token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
                    _write_token(token)
                    status, message = 200, "Gmail is connected. You may close this tab."
                    _auth_result = {"connected": True, "error": ""}
                except Exception as exc:
                    status, message = 400, "Gmail connection failed. Return to Misa for details."
                    _auth_result = {"connected": False, "error": str(exc)[:300]}
            with _lock:
                _auth_state = None
            body = message.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    server = HTTPServer((callback.hostname, callback.port), Callback)

    def serve_once():
        try:
            server.timeout = 600
            server.handle_request()
        finally:
            server.server_close()
            with _lock:
                if _auth_state == state:
                    _auth_state = None
                    _auth_result = {"connected": False, "error": "Gmail authorization timed out."}

    threading.Thread(target=serve_once, name="misa-gmail-oauth", daemon=True).start()
    params = {"client_id": client_id, "redirect_uri": _redirect_uri(), "response_type": "code",
              "scope": SCOPES, "access_type": "offline", "prompt": "consent",
              "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    return {"ok": True, "url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)}


def auth_status() -> dict:
    if _auth_state:
        return dict(_auth_result)
    connected = is_connected()
    return {"connected": connected, "error": "" if connected else _auth_result.get("error", "")}


def _access_token() -> str:
    with _lock:
        token = _read_token()
        if not token.get("refresh_token"):
            raise GmailError("Gmail is not connected. Use start_auth and complete Google consent.")
        if token.get("access_token") and token.get("expires_at", 0) > time.time() + 60:
            return token["access_token"]
        data = {"client_id": _client_id(), "refresh_token": token["refresh_token"],
                "grant_type": "refresh_token"}
        client_secret = get_secret("GOOGLE_OAUTH_CLIENT_SECRET")
        if client_secret:
            data["client_secret"] = client_secret
        response = requests.post("https://oauth2.googleapis.com/token", data=data,
                                 timeout=20, allow_redirects=False)
        if 300 <= response.status_code < 400:
            raise GmailError("Google OAuth returned an unexpected redirect.")
        if response.status_code == 400:
            try:
                if response.json().get("error") == "invalid_grant":
                    TOKEN_PATH.unlink(missing_ok=True)
                    raise GmailError("Gmail authorization expired. Reconnect Gmail in Misa.")
            except ValueError:
                pass
        response.raise_for_status()
        token.update(response.json())
        token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
        _write_token(token)
        return token["access_token"]


def _api(method: str, path: str, payload: dict | None = None, params: dict | None = None) -> dict:
    response = requests.request(
        method, "https://gmail.googleapis.com/gmail/v1/users/me/" + path,
        headers={"Authorization": "Bearer " + _access_token()}, json=payload,
        params=params, timeout=25, allow_redirects=False,
    )
    if 300 <= response.status_code < 400:
        raise GmailError("Gmail returned an unexpected redirect.")
    if not response.ok:
        raise GmailError(f"Gmail API request failed with HTTP {response.status_code}.")
    return response.json() if response.content else {}


def _decode_body(part: dict) -> str:
    data = (part.get("body") or {}).get("data")
    if data:
        try:
            return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
        except (ValueError, TypeError):
            return ""
    return "\n".join(_decode_body(child) for child in part.get("parts", [])
                     if child.get("mimeType") in {"text/plain", "text/html"})


def _headers(message: dict) -> dict:
    return {item.get("name", "").casefold(): item.get("value", "")
            for item in (message.get("payload") or {}).get("headers", [])}


def _message_summary(message: dict) -> dict:
    headers = _headers(message)
    payload = message.get("payload", {})
    body = _decode_body(payload)[:12000]
    return {"id": message.get("id", ""), "thread_id": message.get("threadId", ""),
            "from": headers.get("from", ""), "to": headers.get("to", ""),
            "subject": headers.get("subject", ""), "date": headers.get("date", ""),
            "snippet": message.get("snippet", ""), "body": body}


def search(query: str, limit: int = 10) -> dict:
    """Search Gmail and return bounded message summaries."""
    if not query.strip():
        raise ValueError("Give a Gmail search query.")
    count = max(1, min(int(limit), 20))
    listed = _api("GET", "messages", params={"q": query[:500], "maxResults": count})
    items = []
    for message in listed.get("messages", [])[:count]:
        message_id = quote(str(message["id"]), safe="")
        items.append(_message_summary(_api("GET", f"messages/{message_id}", params={"format": "full"})))
    return {"ok": True, "count": len(items), "messages": items}


def read_thread(thread_id: str) -> dict:
    """Read a complete thread, bounded to the most recent 20 messages."""
    if not thread_id:
        raise ValueError("A Gmail thread ID is required.")
    thread = _api("GET", f"threads/{quote(thread_id, safe='')}", params={"format": "full"})
    return {"ok": True, "thread_id": thread_id,
            "messages": [_message_summary(item) for item in thread.get("messages", [])[-20:]]}


def _email_message(to: str, subject: str, body: str, cc: str = "", bcc: str = "",
                   attachments: list[str] | None = None, in_reply_to: str = "",
                   references: str = "") -> dict:
    recipients = [(name, address) for name, address in getaddresses([to, cc, bcc]) if address]
    primary = [(name, address) for name, address in getaddresses([to]) if address]
    if not primary or any(
        not address or "\n" in address or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address)
        for _, address in recipients
    ):
        raise ValueError("Provide valid recipient email addresses.")
    message = EmailMessage()
    message["To"] = to
    if cc:
        message["Cc"] = cc
    if bcc:
        message["Bcc"] = bcc
    if "\n" in subject or len(subject) > 998:
        raise ValueError("Email subject is invalid or too long.")
    message["Subject"] = subject
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
    if references:
        message["References"] = references
    message.set_content(body)
    for name in attachments or []:
        path = _resolve(name)
        if not path.is_file() or path.stat().st_size > 20_000_000:
            raise ValueError("An attachment is missing, not a file, or exceeds 20 MB.")
        mime, _ = mimetypes.guess_type(path.name)
        maintype, subtype = (mime or "application/octet-stream").split("/", 1)
        message.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    return {"raw": raw}


def draft(to: str, subject: str, body: str, cc: str = "", bcc: str = "",
          attachments: list[str] | None = None) -> dict:
    message = _email_message(to, subject, body, cc, bcc, attachments)
    result = _api("POST", "drafts", {"message": message})
    return {"ok": True, "draft_id": result.get("id"),
            "message_id": (result.get("message") or {}).get("id"), "status": "draft_saved"}


def send(to: str, subject: str, body: str, confirmed: bool, cc: str = "", bcc: str = "",
         attachments: list[str] | None = None) -> dict:
    """Send only after explicit tool approval and report Google's message ID."""
    if not confirmed:
        return {"ok": False, "status": "waiting_approval", "error": "Ask the owner to approve sending this email."}
    result = _api("POST", "messages/send", _email_message(to, subject, body, cc, bcc, attachments))
    return {"ok": True, "message_id": result.get("id"), "thread_id": result.get("threadId"),
            "status": "accepted_by_gmail"}


def reply(thread_id: str, body: str, confirmed: bool) -> dict:
    """Reply to the latest message in a thread without guessing its recipient."""
    if not confirmed:
        return {"ok": False, "status": "waiting_approval", "error": "Ask the owner to approve sending this reply."}
    thread = _api("GET", f"threads/{quote(thread_id, safe='')}", params={"format": "full"})
    messages = thread.get("messages", [])
    if not messages:
        raise GmailError("Gmail thread has no messages.")
    latest = messages[-1]
    headers = _headers(latest)
    from_address = getaddresses([headers.get("from", "")])
    if not from_address or not from_address[0][1]:
        raise GmailError("The latest message has no valid reply address.")
    subject = headers.get("subject", "")
    if not subject.casefold().startswith("re:"):
        subject = "Re: " + subject
    references = " ".join(filter(None, [headers.get("references", ""), headers.get("message-id", "")]))
    mime = _email_message(from_address[0][1], subject, body,
                          in_reply_to=headers.get("message-id", ""), references=references)
    result = _api("POST", "messages/send", {**mime, "threadId": thread_id})
    return {"ok": True, "message_id": result.get("id"), "thread_id": result.get("threadId"),
            "status": "accepted_by_gmail"}
