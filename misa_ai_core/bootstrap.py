"""Compose application dependencies and launch the Docker-compatible desktop app."""

import asyncio
import logging
import os
import signal
import threading

from .application.assistant import Assistant
from .application.session import SessionManager
from .application.state import AssistantState
from .audio.capture import AudioCapture
from .audio.playback import AudioPlayback
from .audio.resampling import AudioSettings
from .config.settings import BASE_DIR
from .providers.gemini_live import GeminiLiveProvider


def main() -> None:
    """Run Qt on the main thread and supervise the asynchronous backend worker."""
    from PyQt6.QtCore import QTimer

    from .display.window import MisaUI

    logging.basicConfig(level=logging.INFO)
    runtime = BASE_DIR / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    pid_file = runtime / "misa.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    state = AssistantState()
    ui = MisaUI(state)
    audio = AudioSettings.load()
    assistant = Assistant(
        state=state,
        presentation=ui,
        sessions=SessionManager(GeminiLiveProvider()),
        capture=AudioCapture(audio),
        playback=AudioPlayback(audio),
    )
    ui.on_command = assistant.submit
    ui.on_close(assistant.request_stop)
    from .agents.whatsapp import start_webhook, stop_webhook

    try:
        start_webhook()
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "WhatsApp webhook did not start: %s", type(exc).__name__
        )

    def runner():
        """Own the backend event loop and close the interface on an unexpected exit."""
        try:
            asyncio.run(assistant.run())
        except Exception:
            logging.getLogger(__name__).exception("Assistant backend stopped")

    def stop(signum, frame):
        """Translate Docker SIGTERM and terminal SIGINT into application shutdown."""
        assistant.request_stop()

    previous = {
        number: signal.signal(number, stop)
        for number in (signal.SIGINT, signal.SIGTERM)
    }
    # Let Python service pending signals while Qt owns the main event loop.
    signal_timer = QTimer()
    signal_timer.timeout.connect(lambda: None)
    signal_timer.start(200)
    worker = threading.Thread(target=runner, name="misa-backend")
    worker.start()
    try:
        ui.run()
    finally:
        assistant.request_stop()
        worker.join()
        signal_timer.stop()
        stop_webhook()
        for number, handler in previous.items():
            signal.signal(number, handler)
        pid_file.unlink(missing_ok=True)
