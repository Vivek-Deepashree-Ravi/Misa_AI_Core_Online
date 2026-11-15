"""Qt WebChannel bridge between JavaScript and application commands."""

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot


class MisaBridge(QObject):
    """Keep the existing HTML/runtime bridge contract."""

    shutdownRequested = pyqtSignal()
    stateChanged = pyqtSignal(str)
    messageAdded = pyqtSignal(str, str)
    mutedChanged = pyqtSignal(bool)
    # Queued delivery keeps runtime-thread callbacks off Qt widgets.
    weatherAlert = pyqtSignal(dict)

    def __init__(self, parent=None):
        """Initialize bridge callbacks shared with the desktop runtime."""
        super().__init__(parent)
        self.on_text_command = None
        self.on_toggle_mute = None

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
