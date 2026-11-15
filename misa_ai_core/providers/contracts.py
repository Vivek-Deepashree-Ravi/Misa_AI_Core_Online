"""Small contracts shared by the application and AI provider adapters."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, AsyncContextManager, Protocol


@dataclass(frozen=True)
class ToolCall:
    """A provider-independent model function call."""

    id: str | None
    name: str
    args: dict = field(default_factory=dict)


@dataclass(frozen=True)
class LiveEvent:
    """Normalized audio, transcription, turn, and tool information."""

    audio: bytes | None = None
    input_text: str = ""
    output_text: str = ""
    turn_complete: bool = False
    tool_calls: tuple[ToolCall, ...] = ()
    reconnect: bool = False


class LiveConnection(Protocol):
    """An active voice session independent of its vendor SDK."""

    def receive(self) -> AsyncIterator[LiveEvent]:
        """Yield normalized incoming events across conversation turns."""
        ...

    async def send_audio(self, pcm: bytes) -> None:
        """Send a 16 kHz mono PCM chunk."""
        ...

    async def send_text(self, text: str) -> None:
        """Submit a complete user text turn."""
        ...

    async def send_tool_results(self, results: list[tuple[ToolCall, dict]]) -> None:
        """Send results associated with their original function calls."""
        ...


class LiveProvider(Protocol):
    """Factory for live voice sessions."""

    def connect(
        self, instructions: str, declarations: list[dict]
    ) -> AsyncContextManager[LiveConnection]:
        """Open a configured session and release its resources on exit."""
        ...


class TextProvider(Protocol):
    """Contract for optional text-generation helpers."""

    def chat(self, prompt: str, **options: Any) -> str:
        """Generate text from a prompt and provider-specific optional settings."""
        ...
