"""Opt-in WhatsApp Business messaging and delivery-status webhook handling."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

from ..config.settings import BASE_DIR, get_secret
from .files import _resolve

log = logging.getLogger(__name__)
CONTACTS_PATH = BASE_DIR / "config" / "whatsapp_contacts.json"
DB_PATH = BASE_DIR / "runtime" / "whatsapp_events.sqlite3"
_server: ThreadingHTTPServer | None = None


class WhatsAppError(RuntimeError):
    """WhatsApp credentials, contact resolution, or API calls failed."""


def _config() -> tuple[str, str, str]:
    token = get_secret("WHATSAPP_ACCESS_TOKEN")
    phone_id = get_secret("WHATSAPP_PHONE_NUMBER_ID")
    version = get_secret("WHATSAPP_GRAPH_API_VERSION", "v26.0")
    if not token or not phone_id:
        raise WhatsAppError("Set WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID to connect WhatsApp.")
    if not version.startswith("v") or not version[1:].replace(".", "").isdigit():
        raise WhatsAppError("WHATSAPP_GRAPH_API_VERSION must look like v26.0.")
    return token, phone_id, version


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=5000")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS events (
            event_key TEXT PRIMARY KEY,
            message_id TEXT NOT NULL,
            contact TEXT NOT NULL DEFAULT '',
            direction TEXT NOT NULL,
            status TEXT NOT NULL,
            timestamp TEXT NOT NULL
        )
    """)
    return connection


def _record(event_key: str, message_id: str, contact: str, direction: str, status: str, timestamp: str) -> None:
    with _connect() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?, ?)",
            (event_key[:200], message_id[:200], contact[:120], direction[:20], status[:40], timestamp[:80]),
        )


def _contact(name: str) -> tuple[str, str]:
    try:
        data = json.loads(CONTACTS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WhatsAppError("Create config/whatsapp_contacts.json with owner-approved contact mappings.") from exc
    if not isinstance(data, dict):
        raise WhatsAppError("WhatsApp contacts must be a JSON object mapping names to E.164 phone numbers.")
    matches = [(str(label), str(number)) for label, number in data.items()
               if str(label).casefold() == name.strip().casefold()]
    if len(matches) != 1:
        raise WhatsAppError("That WhatsApp contact is not uniquely mapped. Ask the owner to add or clarify the contact.")
    label, number = matches[0]
    digits = number.removeprefix("+").replace(" ", "").replace("-", "")
    if not digits.isdigit() or not 8 <= len(digits) <= 15:
        raise WhatsAppError("The mapped WhatsApp number is not a valid E.164 number.")
    return label, digits


def _request(method: str, endpoint: str, payload: dict | None = None, files=None) -> dict:
    token, phone_id, version = _config()
    url = f"https://graph.facebook.com/{version}/{phone_id}/{endpoint}"
    response = requests.request(method, url, headers={"Authorization": f"Bearer {token}"},
                                json=payload, files=files, timeout=30, allow_redirects=False)
    if 300 <= response.status_code < 400:
        raise WhatsAppError("Meta returned an unexpected redirect.")
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not response.ok:
        message = ((data.get("error") or {}).get("message") if isinstance(data, dict) else "")
        raise WhatsAppError(f"WhatsApp API returned HTTP {response.status_code}: {str(message or 'request failed')[:240]}")
    return data if isinstance(data, dict) else {}


def _send_payload(contact_name: str, payload: dict) -> dict:
    label, number = _contact(contact_name)
    payload.update({"messaging_product": "whatsapp", "recipient_type": "individual", "to": number})
    result = _request("POST", "messages", payload)
    messages = result.get("messages") or []
    message_id = messages[0].get("id", "") if messages else ""
    if message_id:
        _record(f"out:{message_id}", message_id, label, "outgoing", "accepted", str(time.time()))
    return {"ok": bool(message_id), "contact": label, "message_id": message_id,
            "status": "accepted_by_meta" if message_id else "unverified"}


def send_text(contact: str, text: str, confirmed: bool) -> dict:
    """Send one user-authorized text to a configured contact, without retrying."""
    if not confirmed:
        return {"ok": False, "status": "waiting_approval", "error": "Ask the owner to approve this WhatsApp message."}
    if not text.strip() or len(text) > 4000:
        raise ValueError("WhatsApp text must contain 1–4000 characters.")
    return _send_payload(contact, {"type": "text", "text": {"preview_url": False, "body": text}})


def send_template(contact: str, template: str, language: str, body_parameters: list[str], confirmed: bool) -> dict:
    """Send an approved WhatsApp template with explicit owner authorization."""
    if not confirmed:
        return {"ok": False, "status": "waiting_approval", "error": "Ask the owner to approve this WhatsApp template message."}
    if not template or not language or any("\n" in value for value in (template, language)):
        raise ValueError("Give the approved template name and language code.")
    components = []
    if body_parameters:
        components.append({"type": "body", "parameters": [
            {"type": "text", "text": str(value)[:1000]} for value in body_parameters[:20]
        ]})
    return _send_payload(contact, {"type": "template", "template": {
        "name": template, "language": {"code": language}, "components": components,
    }})


def send_document(contact: str, path: str, caption: str, confirmed: bool) -> dict:
    """Upload one approved-root file and send it as a WhatsApp document."""
    if not confirmed:
        return {"ok": False, "status": "waiting_approval", "error": "Ask the owner to approve sending this document."}
    file_path = _resolve(path)
    if not file_path.is_file() or file_path.stat().st_size > 20_000_000:
        raise ValueError("The document is missing, not a file, or exceeds 20 MB.")
    token, phone_id, version = _config()
    with file_path.open("rb") as stream:
        response = requests.post(
            f"https://graph.facebook.com/{version}/{phone_id}/media",
            headers={"Authorization": f"Bearer {token}"},
            data={"messaging_product": "whatsapp"},
            files={"file": (file_path.name, stream, "application/octet-stream")},
            timeout=30, allow_redirects=False,
        )
    if 300 <= response.status_code < 400 or not response.ok:
        raise WhatsAppError(f"WhatsApp media upload failed with HTTP {response.status_code}; no message was sent.")
    media_id = response.json().get("id")
    if not media_id:
        raise WhatsAppError("WhatsApp media upload returned no ID; no message was sent.")
    return _send_payload(contact, {"type": "document", "document": {
        "id": media_id, "filename": file_path.name, "caption": caption[:1000],
    }})


def delivery_status(message_id: str) -> dict:
    """Return webhook-reported message states without claiming delivery prematurely."""
    with _connect() as connection:
        rows = connection.execute(
            "SELECT message_id, contact, direction, status, timestamp FROM events WHERE message_id=? ORDER BY timestamp",
            (message_id,),
        ).fetchall()
    if not rows:
        return {"ok": False, "error": "No webhook status has been received for that message ID yet."}
    return {"ok": True, "message_id": message_id, "events": [dict(row) for row in rows]}


def _consume_webhook(payload: dict) -> None:
    now = str(time.time())
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value") or {}
            for status in value.get("statuses", []):
                message_id = str(status.get("id", ""))
                state = str(status.get("status", "unknown"))
                timestamp = str(status.get("timestamp", now))
                if message_id:
                    _record(f"status:{message_id}:{state}:{timestamp}", message_id,
                            str(status.get("recipient_id", "")), "outgoing", state, timestamp)
            for message in value.get("messages", []):
                message_id = str(message.get("id", ""))
                if message_id:
                    # Store metadata only. Incoming contents are not routed to Misa's general-purpose AI.
                    _record(f"in:{message_id}", message_id, str(message.get("from", "")),
                            "incoming", "received_not_routed", str(message.get("timestamp", now)))


def start_webhook() -> ThreadingHTTPServer | None:
    """Start a local signature-verified webhook when all webhook secrets are set."""
    global _server
    secret = get_secret("WHATSAPP_APP_SECRET")
    verify_token = get_secret("WHATSAPP_VERIFY_TOKEN")
    if not secret or not verify_token:
        return None
    if _server is not None:
        return _server
    port = int(get_secret("MISA_WHATSAPP_WEBHOOK_PORT", "8767"))

    class Webhook(BaseHTTPRequestHandler):
        def do_GET(self):
            from urllib.parse import parse_qs, urlparse

            if urlparse(self.path).path != "/webhook/whatsapp":
                self.send_error(404)
                return
            query = parse_qs(urlparse(self.path).query)
            if (query.get("hub.mode", [""])[0] == "subscribe"
                    and hmac.compare_digest(query.get("hub.verify_token", [""])[0], verify_token)):
                body = query.get("hub.challenge", [""])[0].encode()
                self.send_response(200)
            else:
                body = b"Forbidden"
                self.send_response(403)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path.split("?", 1)[0] != "/webhook/whatsapp":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 1_000_000:
                self.send_error(413)
                return
            body = self.rfile.read(length)
            expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
            supplied = self.headers.get("X-Hub-Signature-256", "")
            if not hmac.compare_digest(supplied, expected):
                self.send_error(401)
                return
            try:
                _consume_webhook(json.loads(body))
            except (ValueError, TypeError, sqlite3.Error):
                log.warning("WhatsApp webhook payload could not be processed")
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"OK")

        def log_message(self, _format, *_args):
            return

    _server = ThreadingHTTPServer(("127.0.0.1", port), Webhook)
    _server.daemon_threads = True
    threading.Thread(target=_server.serve_forever, name="misa-whatsapp-webhook", daemon=True).start()
    return _server


def stop_webhook() -> None:
    global _server
    server, _server = _server, None
    if server is not None:
        server.shutdown()
        server.server_close()
