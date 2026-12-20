"""Qt WebChannel bridge between JavaScript and application commands."""

import json

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot


class MisaBridge(QObject):
    """Keep the existing HTML/runtime bridge contract."""

    shutdownRequested = pyqtSignal()
    stateChanged = pyqtSignal(str)
    messageAdded = pyqtSignal(str, str)
    mutedChanged = pyqtSignal(bool)
    # Queued delivery keeps runtime-thread callbacks off Qt widgets.
    weatherAlert = pyqtSignal(dict)
    tasksUpdated = pyqtSignal(dict)
    calendarStatus = pyqtSignal(dict)
    calendarAuthUrl = pyqtSignal(str)
    agentHistory = pyqtSignal(dict)
    desktopPreview = pyqtSignal(dict)
    gmailAuthUrl = pyqtSignal(str)

    def __init__(self, parent=None):
        """Initialize bridge callbacks shared with the desktop runtime."""
        super().__init__(parent)
        self.on_text_command = None
        self.on_toggle_mute = None
        self.on_task_command = None
        self.on_calendar_connect = None
        self.on_gmail_connect = None

    @pyqtSlot(str)
    def sendText(self, text: str):
        """Forward a nonempty text command from JavaScript to the runtime callback."""
        message = str(text or "").strip()
        if message and self.on_text_command:
            self.on_text_command(message)

    @pyqtSlot()
    def toggleMute(self):
        """Forward the interface mute action to its registered callback."""
        if self.on_toggle_mute:
            self.on_toggle_mute()

    @pyqtSlot()
    def requestTasks(self):
        if self.on_task_command:
            self.on_task_command("list", {})

    @pyqtSlot(str, str)
    def taskAction(self, action: str, payload: str):
        if self.on_task_command:
            try:
                data = json.loads(payload or "{}")
            except json.JSONDecodeError:
                data = {}
            self.on_task_command(str(action), data)

    @pyqtSlot()
    def connectCalendar(self):
        if self.on_calendar_connect:
            self.on_calendar_connect()

    @pyqtSlot(str)
    def copyText(self, value: str):
        from PyQt6.QtGui import QGuiApplication

        application = QGuiApplication.instance()
        if application is not None:
            application.clipboard().setText(str(value or ""))

    @pyqtSlot()
    def requestCalendarStatus(self):
        if self.on_task_command:
            self.on_task_command("calendar_status", {})

    @pyqtSlot()
    def requestAgentHistory(self):
        if self.on_task_command:
            self.on_task_command("agent_history", {})

    @pyqtSlot()
    def requestDesktopPreview(self):
        if self.on_task_command:
            self.on_task_command("desktop_preview", {})

    @pyqtSlot()
    def connectGmail(self):
        if self.on_gmail_connect:
            self.on_gmail_connect()
