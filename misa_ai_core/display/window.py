"""Render the desktop HUD and translate application events into Qt signals.

Weather alerts appear in the conversation view. Backend commands are queued by
MisaUI; provider sessions and audio streams remain outside the GUI thread.
"""

from __future__ import annotations

import json
import logging
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from PyQt6.QtCore import QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWebChannel import QWebChannel
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication, QMainWindow

from ..application.events import (
    MessageAdded,
    MutedChanged,
    ShutdownRequested,
    StateChanged,
    TasksUpdated,
    TextCommand,
    ToggleMute,
)
from ..application.state import AssistantState
from ..tools.weather import (
    configure_weather,
    get_current_weather,
    start_weather_monitor,
)
from .bridge import MisaBridge

log = logging.getLogger(__name__)
WEB_DIR = Path(__file__).resolve().parent / "web"
INDEX_FILE = WEB_DIR / "index.html"


class MainWindow(QMainWindow):
    locationReady = pyqtSignal(str, str)

    def __init__(self, state: AssistantState):
        """Build the Qt web view, bridge, context timer, and location worker."""
        super().__init__()
        self.state = state
        self.setWindowTitle("Misa AI")
        self.setMinimumSize(480, 360)
        self._closed = False
        self._page_ready = False
        self._weather = {}
        self._weather_checked_at = -float("inf")
        self._weather_events = Queue(maxsize=100)
        self._latest_alert = None
        self._alert_until = 0.0
        self._stop_weather = None
        # Fail clearly when a companion file wasn't copied.
        self._hud_css = (WEB_DIR / "hud.css").read_text(encoding="utf-8")
        self._hud_js = (WEB_DIR / "hud.js").read_text(encoding="utf-8")

        self.view = QWebEngineView(self)
        self.setCentralWidget(self.view)
        self.bridge = MisaBridge(self)
        self.channel = QWebChannel(self.view.page())
        self.channel.registerObject("misa", self.bridge)
        self.view.page().setWebChannel(self.channel)

        self.location_label = "Finding approximate location…"
        self.location_timezone = None
        self.location_loading = True
        self.locationReady.connect(self.set_location_label)
        self.context_timer = QTimer(self)
        self.context_timer.timeout.connect(self.update_context_display)
        self.view.loadStarted.connect(self._page_loading)
        self.view.loadFinished.connect(self.start_context_display)
        self.view.load(QUrl.fromLocalFile(str(INDEX_FILE)))
        self.fullscreen_shortcut = QShortcut(QKeySequence("F11"), self)
        self.fullscreen_shortcut.activated.connect(self.toggle_fullscreen)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.shutdown)
        threading.Thread(
            target=self.fetch_location, name="misa-location", daemon=True
        ).start()

    def fetch_location(self):
        """Resolve approximate IP location and configure weather and display timezone."""
        label, timezone_name = "Location unavailable", ""
        try:
            response = requests.get("https://ipwho.is/", timeout=(3, 8))
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict) and data.get("success") is True:
                parts = (data.get("city"), data.get("region"), data.get("country"))
                place = ", ".join(
                    p.strip() for p in parts if isinstance(p, str) and p.strip()
                )
                if place:
                    label = f"{place} · approximate via IP"
                configure_weather(
                    data.get("latitude"),
                    data.get("longitude"),
                    place or "Approximate location",
                )
                zone = data.get("timezone")
                candidate = zone.get("id") if isinstance(zone, dict) else None
                if isinstance(candidate, str) and candidate:
                    ZoneInfo(candidate)
                    timezone_name = candidate
        except (requests.RequestException, ValueError, ZoneInfoNotFoundError):
            log.warning("Location/timezone lookup failed", exc_info=True)
        if not self._closed:
            try:
                self.locationReady.emit(label, timezone_name)
            except RuntimeError:
                pass  # Qt object was destroyed during the network call.

    @pyqtSlot(str, str)
    def set_location_label(self, label, timezone_name):
        """Apply location-worker results on the GUI thread."""
        self.location_label = label
        self.location_timezone = timezone_name or None
        self.state.set_location(label, self.location_timezone)
        self.location_loading = False
        self._weather_checked_at = -float("inf")

    def _page_loading(self):
        """Pause context updates while the web document is being replaced."""
        self._page_ready = False

    def start_context_display(self, loaded):
        """Inject HUD assets after a successful page load."""
        if not loaded or self._closed:
            self._page_ready = False
            self.context_timer.stop()
            return
        # Asset injection avoids changing the user's existing index.html/app.js.
        script = (
            '(() => { let s = document.getElementById("misa-hud-style");'
            'if (!s) { s = document.createElement("style");'
            's.id = "misa-hud-style"; document.head.appendChild(s); }'
            f"s.textContent = {json.dumps(self._hud_css)}; }})();\n" + self._hud_js
        )
        self.view.page().runJavaScript(script, self._hud_loaded)

    def _hud_loaded(self, _result):
        """Start weather monitoring and periodic context updates after asset injection."""
        if self._closed:
            return
        self._page_ready = True
        if self._stop_weather is None:
            self._stop_weather = start_weather_monitor(self._weather_events.put_nowait)
        self.update_context_display()
        self.context_timer.start(1000)

    def _drain_weather_events(self):
        # Only the GUI thread consumes these messages or touches the web view.
        """Deliver queued weather alerts through GUI-thread bridge signals."""
        for _ in range(20):
            try:
                event = self._weather_events.get_nowait()
            except Empty:
                break
            self._latest_alert = event
            self._alert_until = time.monotonic() + 120
            self.bridge.messageAdded.emit(
                "misa", event.get("message", "Weather update")
            )
            self.bridge.weatherAlert.emit(event)

    def update_context_display(self):
        """Refresh the display clock and periodically publish cached weather data."""
        if not self._page_ready or self._closed:
            return
        self._drain_weather_events()
        if self.location_timezone:
            now = datetime.now(ZoneInfo(self.location_timezone))
            clock = {
                "time": now.strftime("%H:%M:%S"),
                "date": now.strftime("%A, %d %B %Y"),
                "timezone": self.location_timezone,
            }
        else:
            clock = {
                "time": "--:--:--",
                "timezone": "",
                "date": "Finding local time…"
                if self.location_loading
                else "Location timezone unavailable",
            }
        # Clock ticks each second; weather payload is only copied every 15 seconds.
        tick = time.monotonic()
        weather_changed = tick - self._weather_checked_at >= 15
        if weather_changed:
            self._weather = get_current_weather(wait=False)
            self._weather_checked_at = tick
        data = {
            **clock,
            "location": self.location_label,
            "alert": self._latest_alert if tick < self._alert_until else None,
        }
        if weather_changed:
            w = self._weather
            data["weather"] = {
                k: w.get(k)
                for k in (
                    "ok",
                    "display_text",
                    "temperature_c",
                    "description",
                    "feels_like_c",
                    "humidity_percent",
                    "wind_kmh",
                    "daily",
                    "advice",
                    "advice_period",
                    "stale",
                    "updating",
                    "retrieved_at",
                    "timezone",
                    "valid_at",
                    "note",
                )
            }
        self.view.page().runJavaScript(
            f"window.misaHud && window.misaHud.update({json.dumps(data)});"
        )

    def toggle_fullscreen(self):
        """Switch between fullscreen and normal window modes."""
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def shutdown(self):
        """Stop interface timers and request weather-monitor shutdown."""
        self._closed = True
        self.context_timer.stop()
        if self._stop_weather is not None:
            self._stop_weather.set()

    def closeEvent(self, event):
        """Stop background interface work before accepting the window close event."""
        self.shutdown()
        super().closeEvent(event)


class MisaUI:
    """Project application events into Qt signals and translate user commands."""

    def __init__(self, state: AssistantState):
        """Create the Qt window on the main thread and prepare command callbacks."""
        self._app = QApplication.instance() or QApplication(sys.argv)
        self.on_command = None
        self._window = MainWindow(state)
        self._window.bridge.on_text_command = self._send_text
        self._window.bridge.on_toggle_mute = self._toggle_mute
        self._window.bridge.on_task_command = self._task_command
        self._window.bridge.on_calendar_connect = self._connect_calendar
        self._window.bridge.on_gmail_connect = self._connect_gmail
        self._window.bridge.shutdownRequested.connect(self._window.close)
        self._window.showFullScreen()

    def _send_text(self, text: str) -> None:
        """Queue typed input without calling a provider session from the GUI thread."""
        if self.on_command:
            self.on_command(TextCommand(text))

    def _toggle_mute(self) -> None:
        """Ask the controller to persist and publish a listening-mode transition."""
        if self.on_command:
            self.on_command(ToggleMute())

    def _task_command(self, action: str, payload: dict) -> None:
        from ..application.events import TaskCommand

        if self.on_command:
            self.on_command(TaskCommand(action, payload))

    def _connect_calendar(self) -> None:
        from ..tools.google_calendar import start_oauth

        try:
            auth = start_oauth()
            if auth.get("url"):
                self._window.bridge.calendarAuthUrl.emit(auth["url"])
                message = "Copy the Google authorization link from the Tasks panel and open it in your browser."
            else:
                message = auth.get("message", "Google Calendar is connected.")
            self._window.bridge.messageAdded.emit("misa", message)
        except Exception as exc:
            self._window.bridge.messageAdded.emit("misa", str(exc))

    def _connect_gmail(self) -> None:
        from ..agents.gmail import start_oauth

        try:
            auth = start_oauth()
            if auth.get("url"):
                self._window.bridge.gmailAuthUrl.emit(auth["url"])
                message = "Open the Gmail authorization link shown in the Agents panel."
            else:
                message = auth.get("message", "Gmail is connected.")
            self._window.bridge.messageAdded.emit("misa", message)
        except Exception as exc:
            self._window.bridge.messageAdded.emit("misa", str(exc))

    def publish(self, event) -> None:
        """Emit queued Qt signals while application state remains backend-owned."""
        bridge = self._window.bridge
        if isinstance(event, StateChanged):
            bridge.stateChanged.emit(event.state)
        elif isinstance(event, MutedChanged):
            bridge.mutedChanged.emit(event.muted)
        elif isinstance(event, MessageAdded):
            bridge.messageAdded.emit(event.role, event.text)
        elif isinstance(event, TasksUpdated):
            if event.data.get("action") == "calendar_status":
                bridge.calendarStatus.emit(event.data.get("result", {}))
            elif event.data.get("action") in {"agent_history", "gmail_status"}:
                bridge.agentHistory.emit(event.data)
            elif event.data.get("action") == "desktop_preview":
                bridge.desktopPreview.emit(event.data.get("result", {}))
            else:
                bridge.tasksUpdated.emit(event.data)
        elif isinstance(event, ShutdownRequested):
            bridge.shutdownRequested.emit()

    def on_close(self, callback) -> None:
        """Register cooperative backend shutdown when the desktop window closes."""
        self._app.aboutToQuit.connect(callback)

    def run(self) -> int:
        """Run Qt's event loop on its owning main thread."""
        return self._app.exec()
