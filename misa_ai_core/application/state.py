"""Own assistant state, fresh clock context, and persisted listening controls."""

import json
import os
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..config.settings import BASE_DIR

STATE_FILE = BASE_DIR / "runtime" / "listening_state.json"
WAKE_PATTERN = re.compile(r"\bmisa\b", re.IGNORECASE)
MUTE_PATTERN = re.compile(r"\b(mute|stop listening|go silent)\b", re.IGNORECASE)
LISTENING_MUTE_ACTIONS = {
    "listening_mute",
    "assistant_mute",
    "mute_listening",
    "stop_listening",
}
LISTENING_UNMUTE_ACTIONS = {
    "listening_unmute",
    "assistant_unmute",
    "unmute_listening",
    "start_listening",
}


def normalized_action(args: dict) -> str:
    """Normalize tool action aliases before checking listening policy."""
    return (
        str(args.get("action") or "")
        .lower()
        .strip()
        .replace("-", "_")
        .replace(" ", "_")
    )


def get_listening_muted(default: bool = False) -> bool:
    """Read the shared CLI state, using a default when the file is unavailable."""
    try:
        return bool(
            json.loads(STATE_FILE.read_text(encoding="utf-8")).get("muted", default)
        )
    except (OSError, ValueError, TypeError, AttributeError):
        return default


def set_listening_muted(muted: bool) -> None:
    """Persist response-suppression mode for the application and CLI."""
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps({"muted": bool(muted)}, indent=2) + "\n", encoding="utf-8"
    )


def fresh_clock_context(timezone_name=None) -> dict:
    """Read a requested timezone or the configured fallback from the host clock."""
    zone_name = timezone_name or os.getenv("MISA_TIMEZONE", "Asia/Kolkata")
    try:
        zone = ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        if timezone_name:
            return {"ok": False, "error": "Invalid or unavailable timezone."}
        zone, zone_name = timezone.utc, "UTC"
    now = datetime.now(zone)
    return {
        "ok": True,
        "source": "system_clock",
        "timestamp": now.isoformat(timespec="seconds"),
        "date": now.strftime("%A, %d %B %Y"),
        "time_24h": now.strftime("%H:%M:%S"),
        "time_12h": now.strftime("%I:%M:%S %p"),
        "timezone": zone_name,
        "utc_offset": now.strftime("%z"),
        "note": "Host clock; already timezone-converted. Location is approximate.",
    }


@dataclass
class AssistantState:
    """Keep application-owned activity state and a synchronized location snapshot."""

    muted: bool = False
    speaking: bool = False
    status: str = "INITIALISING"
    connected: bool = False
    startup_briefing_done: bool = False
    user_started: bool = False
    location: str = "Finding approximate location…"
    location_timezone: str | None = None
    _location_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _audio_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def set_speaking(self, value: bool) -> None:
        """Share playback activity safely with the microphone callback thread."""
        with self._audio_lock:
            self.speaking = bool(value)

    def is_speaking(self) -> bool:
        """Read playback activity from the microphone callback thread."""
        with self._audio_lock:
            return self.speaking

    def set_location(self, label: str, timezone_name: str | None) -> None:
        """Publish the GUI's location result as a plain synchronized snapshot."""
        with self._location_lock:
            self.location, self.location_timezone = label, timezone_name

    def current_context(self, timezone_name=None) -> dict:
        """Read fresh time and location without accessing Qt objects."""
        if timezone_name is not None and not isinstance(timezone_name, str):
            return {"ok": False, "error": "Timezone must be an IANA timezone name."}
        with self._location_lock:
            location, zone = self.location, self.location_timezone
        result = fresh_clock_context((timezone_name or "").strip() or zone)
        result["location"] = location
        result["timezone_source"] = (
            "requested" if timezone_name else "IP location or configured fallback"
        )
        return result
