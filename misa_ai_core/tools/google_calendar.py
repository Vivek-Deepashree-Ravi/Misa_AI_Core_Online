"""Google Calendar OAuth and REST client using local, private token storage."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

import requests

from ..config.settings import BASE_DIR, get_secret

SCOPES = "https://www.googleapis.com/auth/calendar.events https://www.googleapis.com/auth/calendar.events.freebusy"
TOKEN_PATH = BASE_DIR / "config" / "google_calendar_token.json"
_lock = threading.RLock()
_auth_state: str | None = None
_pkce_verifier: str | None = None
_auth_result = {"connected": False, "error": "Authorization has not completed."}


class CalendarError(RuntimeError):
    """Calendar isn't configured, authorized, or reachable."""


def _client_id() -> str:
    value = get_secret("GOOGLE_OAUTH_CLIENT_ID")
    if not value:
        raise CalendarError("Google Calendar OAuth is not configured. Set GOOGLE_OAUTH_CLIENT_ID in .env.")
    return value


def _redirect_uri() -> str:
    return get_secret("GOOGLE_OAUTH_REDIRECT_URI", "http://127.0.0.1:8765/oauth2callback")


def _write_token(token: dict) -> None:
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = TOKEN_PATH.with_suffix(".tmp")
    temporary.write_text(json.dumps(token), encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, TOKEN_PATH)
    os.chmod(TOKEN_PATH, 0o600)


def _read_token() -> dict:
    try:
        return json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def is_connected() -> bool:
    return bool(_read_token().get("refresh_token"))


def _exchange_code(code: str, verifier: str) -> None:
    data = {"client_id": _client_id(), "code": code, "code_verifier": verifier,
            "grant_type": "authorization_code", "redirect_uri": _redirect_uri()}
    client_secret = get_secret("GOOGLE_OAUTH_CLIENT_SECRET")
    if client_secret:
        data["client_secret"] = client_secret
    response = requests.post("https://oauth2.googleapis.com/token", data=data,
                             timeout=20, allow_redirects=False)
    if 300 <= response.status_code < 400:
        raise CalendarError("Google OAuth returned an unexpected redirect.")
    response.raise_for_status()
    result = response.json()
    if not result.get("refresh_token"):
        result["refresh_token"] = _read_token().get("refresh_token", "")
    if not result.get("refresh_token"):
        raise CalendarError("Google authorized the app but did not return a refresh token. Revoke access and connect again.")
    result["expires_at"] = time.time() + int(result.get("expires_in", 3600))
    _write_token(result)


def start_oauth() -> dict:
    """Start a loopback callback server and return a PKCE-protected consent URL."""
    global _auth_state, _pkce_verifier, _auth_result
    if is_connected():
        return {"ok": True, "connected": True, "message": "Google Calendar is already connected."}
    client_id = _client_id()
    callback = urlparse(_redirect_uri())
    if callback.hostname not in {"127.0.0.1", "localhost"} or not callback.port:
        raise CalendarError("OAuth redirect URI must use a localhost callback with an explicit port.")
    with _lock:
        if _auth_state:
            raise CalendarError("Google Calendar authorization is already waiting for a callback.")
        _auth_state = secrets.token_urlsafe(32)
        _pkce_verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(_pkce_verifier.encode()).digest()).decode().rstrip("=")
        _auth_result = {"connected": False, "error": "Waiting for Google authorization."}
        state, verifier = _auth_state, _pkce_verifier

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            global _auth_state, _pkce_verifier, _auth_result
            query = parse_qs(urlparse(self.path).query)
            good = query.get("state", [""])[0] == state
            if urlparse(self.path).path != callback.path or not good:
                body = b"Invalid authorization callback. Return to Misa and try again."
                self.send_response(400)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            code = query.get("code", [""])[0]
            try:
                if not code:
                    raise CalendarError(query.get("error", ["Google authorization was denied."])[0])
                _exchange_code(code, verifier)
                _auth_result = {"connected": True, "error": ""}
                status, message = 200, "Google Calendar is connected. You may close this tab."
            except Exception as exc:
                _auth_result = {"connected": False, "error": str(exc)}
                status, message = 400, "Google Calendar connection failed. Return to Misa for details."
            with _lock:
                _auth_state = None
                _pkce_verifier = None
            body = message.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    server = HTTPServer((callback.hostname, callback.port), Callback)
    def wait_for_callback():
        global _auth_state, _pkce_verifier, _auth_result
        deadline = time.monotonic() + 600
        try:
            while True:
                with _lock:
                    waiting = _auth_state == state
                if not waiting:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    with _lock:
                        if _auth_state == state:
                            _auth_state = None
                            _pkce_verifier = None
                            _auth_result = {"connected": False, "error": "Google authorization timed out."}
                    break
                server.timeout = remaining
                server.handle_request()
        finally:
            server.server_close()
            with _lock:
                if _auth_state == state:
                    _auth_state = None
                    _pkce_verifier = None
                    if not _auth_result.get("connected") and _auth_result.get("error") == "Waiting for Google authorization.":
                        _auth_result["error"] = "Google authorization timed out."
    threading.Thread(target=wait_for_callback, name="misa-google-oauth", daemon=True).start()
    params = {"client_id": client_id, "redirect_uri": _redirect_uri(), "response_type": "code",
              "scope": SCOPES, "access_type": "offline", "prompt": "consent",
              "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)
    return {"ok": True, "url": url, "message": "Open the returned URL to authorize Google Calendar."}


def auth_status() -> dict:
    if _auth_state is not None:
        return dict(_auth_result)
    connected = is_connected()
    return {"connected": connected,
            "error": "" if connected else _auth_result.get("error", "")}


def _access_token() -> str:
    with _lock:
        token = _read_token()
        if not token.get("refresh_token"):
            raise CalendarError("Google Calendar is not connected. Use the Connect Google Calendar button first.")
        if token.get("access_token") and token.get("expires_at", 0) > time.time() + 60:
            return token["access_token"]
        data = {"client_id": _client_id(), "refresh_token": token["refresh_token"], "grant_type": "refresh_token"}
        client_secret = get_secret("GOOGLE_OAUTH_CLIENT_SECRET")
        if client_secret:
            data["client_secret"] = client_secret
        response = requests.post("https://oauth2.googleapis.com/token", data=data,
                                 timeout=20, allow_redirects=False)
        if 300 <= response.status_code < 400:
            raise CalendarError("Google OAuth returned an unexpected redirect.")
        if response.status_code == 400:
            try:
                error = response.json().get("error")
            except (ValueError, AttributeError):
                error = None
            if error == "invalid_grant":
                TOKEN_PATH.unlink(missing_ok=True)
                raise CalendarError("Google Calendar authorization expired. Reconnect it from the Tasks dashboard.")
        response.raise_for_status()
        refreshed = response.json()
        token.update(refreshed)
        token["expires_at"] = time.time() + int(refreshed.get("expires_in", 3600))
        _write_token(token)
        return token["access_token"]


def _api(method: str, path: str, **kwargs) -> dict:
    response = requests.request(method, "https://www.googleapis.com/calendar/v3" + path,
                                headers={"Authorization": "Bearer " + _access_token()},
                                timeout=25, allow_redirects=False, **kwargs)
    if 300 <= response.status_code < 400:
        raise CalendarError("Google Calendar returned an unexpected redirect.")
    if response.status_code == 409:
        raise CalendarError("Calendar event already exists.")
    if not response.ok:
        message = "Google Calendar request failed."
        try:
            message = response.json().get("error", {}).get("message", message)
        except (ValueError, AttributeError):
            pass
        raise CalendarError(message[:400])
    return response.json() if response.content else {}


def list_events(start: datetime | None = None, end: datetime | None = None, max_results: int = 1000) -> dict:
    """Read calendar events; defaults to the upcoming seven days."""
    zone = get_secret("MISA_TIMEZONE", "Asia/Kolkata")
    now = datetime.now().astimezone()
    start = start or now
    end = end or (now + timedelta(days=7))
    limit = max(1, min(int(max_results), 1000))
    result = {"items": []}
    page_token = None
    while len(result["items"]) < limit:
        params = {"timeMin": start.isoformat(), "timeMax": end.isoformat(),
                  "singleEvents": "true", "orderBy": "startTime",
                  "maxResults": min(250, limit - len(result["items"])), "timeZone": zone}
        if page_token:
            params["pageToken"] = page_token
        page = _api("GET", "/calendars/primary/events", params=params)
        for event in page.get("items", []):
            result["items"].append({key: event[key] for key in
                ("id", "summary", "start", "end", "status", "location") if key in event})
        page_token = page.get("nextPageToken")
        if not page_token:
            break
    if page_token:
        result["truncated"] = True
    return result


def check_availability(start: datetime, end: datetime) -> dict:
    if end <= start:
        raise ValueError("Availability end must be after start")
    result = _api("POST", "/freeBusy", json={"timeMin": start.isoformat(), "timeMax": end.isoformat(),
                                                "timeZone": get_secret("MISA_TIMEZONE", "Asia/Kolkata"),
                                                "items": [{"id": "primary"}]})
    busy = result.get("calendars", {}).get("primary", {}).get("busy", [])
    errors = result.get("calendars", {}).get("primary", {}).get("errors", [])
    if errors:
        raise CalendarError("Google Calendar availability could not be verified.")
    return {"available": not busy, "busy": busy, "start": start.isoformat(), "end": end.isoformat()}


def create_event(summary: str, start: datetime, end: datetime, description: str = "", event_id: str = "", reminder_minutes: int | None = None) -> dict:
    if end <= start:
        raise ValueError("Event end must be after start")
    event = {"summary": summary[:250], "description": description[:1000],
             "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()}}
    if reminder_minutes is not None:
        reminder_minutes = int(reminder_minutes)
        if not 0 <= reminder_minutes <= 40320:
            raise ValueError("Reminder must be between 0 and 40320 minutes")
        event["reminders"] = {"useDefault": False, "overrides": [{"method": "popup", "minutes": reminder_minutes}]}
    if event_id:
        event["id"] = hashlib.sha256(event_id.encode()).hexdigest()[:32]
    try:
        return _api("POST", "/calendars/primary/events", json=event)
    except CalendarError as exc:
        if "already exists" not in str(exc):
            raise
        return _api("GET", "/calendars/primary/events/" + event["id"])


def create_recurring_event(summary: str, start: datetime, end: datetime,
                           recurrence: str, timezone: str, event_id: str = "",
                           reminder_minutes: int | None = None,
                           description: str = "") -> dict:
    """Create a recurring Calendar event with explicit timezone and popup reminder."""
    if end <= start:
        raise ValueError("Event end must be after start")
    rule = str(recurrence).strip()
    if not rule.startswith("RRULE:") or len(rule) > 256:
        raise ValueError("A valid RRULE recurrence is required")
    event = {
        "summary": summary[:250], "description": description[:1000],
        "start": {"dateTime": start.isoformat(), "timeZone": timezone},
        "end": {"dateTime": end.isoformat(), "timeZone": timezone},
        "recurrence": [rule],
    }
    if reminder_minutes is not None:
        reminder_minutes = int(reminder_minutes)
        if not 0 <= reminder_minutes <= 40320:
            raise ValueError("Reminder must be between 0 and 40320 minutes")
        event["reminders"] = {"useDefault": False, "overrides": [
            {"method": "popup", "minutes": reminder_minutes}]}
    if event_id:
        event["id"] = hashlib.sha256(event_id.encode()).hexdigest()[:32]
    try:
        return _api("POST", "/calendars/primary/events", json=event)
    except CalendarError as exc:
        if "already exists" not in str(exc):
            raise
        return _api("GET", "/calendars/primary/events/" + event["id"])


def update_event(event_id: str, changes: dict) -> dict:
    allowed = {"summary", "description", "start", "end", "reminders"}
    patch = {key: value for key, value in changes.items() if key in allowed}
    if not patch:
        raise ValueError("No supported event changes were supplied")
    return _api("PATCH", "/calendars/primary/events/" + quote(event_id, safe=""), json=patch)


def get_event(event_id: str) -> dict:
    return _api("GET", "/calendars/primary/events/" + quote(event_id, safe=""))


def delete_event(event_id: str) -> dict:
    _api("DELETE", "/calendars/primary/events/" + quote(event_id, safe=""))
    return {"deleted": True, "event_id": event_id}


def calendar_today() -> dict:
    now = datetime.now().astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return list_events(start, start + timedelta(days=1))
