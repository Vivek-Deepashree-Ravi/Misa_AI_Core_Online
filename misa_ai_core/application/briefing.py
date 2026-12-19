"""Prepare a short personal welcome with optional current local weather."""

import asyncio
import json

from ..tools.weather import get_current_weather
from .state import fresh_clock_context


class StartupBriefing:
    """Keep startup evidence gathering separate from conversation handling."""

    def __init__(self, assistant):
        """Retain application state and its current session boundary."""
        self.assistant = assistant

    async def _startup_weather(self):
        # IP location runs independently in the HUD; briefly wait for coordinates.
        """Wait briefly for location-aware weather and return a compact briefing."""
        result = {"ok": False, "error": "Weather is not available yet."}
        for _ in range(8):
            result = await asyncio.to_thread(get_current_weather, wait=True)
            if result.get("ok"):
                # Keep the briefing small; do not send seven days of hourly data.
                fields = (
                    "ok",
                    "stale",
                    "location",
                    "temperature_c",
                    "description",
                    "feels_like_c",
                    "valid_at",
                    "timezone",
                    "advice",
                )
                brief = {key: result.get(key) for key in fields}
                daily = result.get("daily") or []
                brief["today"] = daily[0] if daily else None
                return brief
            await asyncio.sleep(1)
        return result

    async def run(self, session):
        """Gather startup evidence and submit one welcome before conversation begins."""
        if self.assistant.state.startup_briefing_done:
            return
        print("[Startup] Preparing a personal welcome", flush=True)

        async def bounded(coroutine):
            """Limit a startup lookup duration and convert failures into a result payload."""
            try:
                return await asyncio.wait_for(coroutine, timeout=35)
            except Exception as exc:
                return {
                    "ok": False,
                    "error": "Startup lookup unavailable: " + type(exc).__name__,
                }

        weather = await bounded(self._startup_weather())
        if self.assistant.connection is not session:
            return
        if self.assistant.state.muted or self.assistant.state.user_started:
            # Never interrupt a conversation that began while lookups were running.
            self.assistant.state.startup_briefing_done = True
            print(
                "[Startup] Skipped welcome: muted or conversation already started",
                flush=True,
            )
            return
        payload = {
            "clock": fresh_clock_context(),
            "weather": weather,
        }
        instruction = (
            "STARTUP WELCOME: Welcome Sonu warmly and naturally, using the time of day. "
            "Keep it personal and brief: say you are ready to help with what he is working "
            "on, and ask what he would like to take care of. You may add one short local "
            "weather note only when the supplied weather is current and useful. If weather "
            "failed or is stale, leave it out. Use only supplied evidence; do not call tools "
            "for this welcome. Do not give unsolicited news or a generic feature list. After "
            "this, continue normal conversation and do not repeat the startup welcome.\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        # Mark before sending: an uncertain network acknowledgement must not cause
        # duplicate welcomes on automatic reconnect. Resets on a real process restart.
        self.assistant.state.startup_briefing_done = True
        await session.send_text(instruction)
        print("[Startup] Welcome submitted", flush=True)
