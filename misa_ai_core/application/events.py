"""Provider-independent commands and presentation events."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class TextCommand:
    """Submit a typed user turn."""

    text: str


@dataclass(frozen=True)
class ToggleMute:
    """Toggle assistant response suppression."""


@dataclass(frozen=True)
class StopCommand:
    """Request application shutdown."""


Command = TextCommand | ToggleMute | StopCommand


@dataclass(frozen=True)
class StateChanged:
    """Publish the current visual assistant status."""

    state: str


@dataclass(frozen=True)
class MutedChanged:
    """Publish response-suppression changes."""

    muted: bool


@dataclass(frozen=True)
class MessageAdded:
    """Append a plain-text conversation or error message."""

    role: str
    text: str


@dataclass(frozen=True)
class ShutdownRequested:
    """Ask the presentation layer to close on its owning thread."""


Event = StateChanged | MutedChanged | MessageAdded | ShutdownRequested


class Presentation(Protocol):
    """UI boundary implemented by Qt and lightweight test doubles."""

    def publish(self, event: Event) -> None:
        """Deliver an application event without touching widgets across threads."""
        ...
