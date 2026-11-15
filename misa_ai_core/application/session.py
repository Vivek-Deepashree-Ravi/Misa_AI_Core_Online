"""Own live-session connection, reconnect, cancellation, and resource cleanup."""

import asyncio
import logging

log = logging.getLogger(__name__)


class SessionManager:
    """Supervise one connection and its tasks until the application stops."""

    def __init__(self, provider, reconnect_delay: float = 3):
        """Accept a live provider and a configurable reconnect delay."""
        self.provider = provider
        self.reconnect_delay = reconnect_delay

    async def run(self, assistant) -> None:
        """Reconnect failed sessions while never retaining a closed connection."""
        while not assistant.stopping.is_set():
            assistant.set_status("THINKING")
            try:
                async with self.provider.connect(
                    assistant.build_instructions(), assistant.registry.declarations()
                ) as connection:
                    assistant.connection = connection
                    assistant.state.connected = True
                    assistant.set_status("LISTENING")
                    print("[Misa] Connected", flush=True)
                    await assistant.run_connection(connection)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Live session failed: %s", type(exc).__name__)
            finally:
                assistant.connection = None
                assistant.state.connected = False
                assistant.set_speaking(False)
            if not assistant.stopping.is_set():
                try:
                    await asyncio.wait_for(
                        assistant.stopping.wait(), self.reconnect_delay
                    )
                except asyncio.TimeoutError:
                    pass
