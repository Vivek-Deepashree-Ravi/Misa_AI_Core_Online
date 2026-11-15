"""Tool schemas bound to their application handlers in one registry."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .market import TOOL_DECLARATION as ANGEL_TOOL

TOOL_SCHEMAS = [
    {
        "name": "get_current_weather",
        "description": (
            "Get current weather for the approximate location shown on Misa's display. "
            "Returns Celsius temperature, feels-like temperature, humidity, wind, "
            "conditions and data time. Call before answering local current-weather "
            "questions. Use the returned timestamp and units. If unavailable, say so; "
            "never invent weather. Does not provide future forecasts."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "get_current_context",
        "description": (
            "Fetch current time, full date, weekday, month, year and "
            "approximate location. Call freshly for current time/date/location "
            "questions. Use Asia/Kolkata for Indian Standard Time or omit "
            "timezone for the display timezone."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "timezone": {
                    "type": "STRING",
                    "description": (
                        "Optional IANA timezone, e.g. Asia/Kolkata. "
                        "Omit for the display timezone."
                    ),
                },
            },
        },
    },
    ANGEL_TOOL,
    {
        "name": "web_search",
        "description": (
            "Search live sources before answering current/latest facts, source links, news, "
            "prices, schedules, or recent public research. Use mode=news for current events. "
            "Returns sources and fetch time; ok=false means facts were not verified. "
            "Training cutoff is not today. Do not use for ordinary conversation."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Search query",
                },
                "timelimit": {
                    "type": "STRING",
                    "description": "Optional recency: d=day, w=week, m=month, y=year (web only). News defaults to w.",
                },
                "mode": {
                    "type": "STRING",
                    "description": "search, news or compare",
                },
                "items": {
                    "type": "ARRAY",
                    "items": {"type": "STRING"},
                    "description": "Items to compare",
                },
                "aspect": {
                    "type": "STRING",
                    "description": "Comparison aspect",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "social_insights",
        "description": (
            "Answers Instagram, IG, TikTok, and Zernio analytics questions for connected accounts. "
            "Use for followers, engagement, post performance, views, likes, comments, shares, reach, "
            "latest posts, last N posts, and account status."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "question": {
                    "type": "STRING",
                    "description": "The original social analytics question.",
                },
                "platform": {
                    "type": "STRING",
                    "description": "instagram | tiktok | both",
                },
                "action": {
                    "type": "STRING",
                    "description": (
                        "ask | followers | accounts | latest_post | summary | recent_posts"
                    ),
                },
                "days": {
                    "type": "INTEGER",
                    "description": "Days of analytics to inspect.",
                },
                "post_count": {
                    "type": "INTEGER",
                    "description": "Number of recent posts requested.",
                },
                "username": {
                    "type": "STRING",
                    "description": "Optional account username.",
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "device_controls",
        "description": (
            "Controls this Linux laptop audio and assistant listening mode only. Use listening_mute/listening_unmute "
            "when the user asks Misa to mute itself, stop listening, wake up, or listen again. "
            "Use speaker_mute/speaker_unmute only when the user asks to mute or unmute sound, volume, "
            "audio output, or speakers. Also controls the default laptop output volume. "
            "Do not use for room lights, desktop apps, files, keyboard, mouse, or general computer automation."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": (
                        "listening_mute | listening_unmute | speaker_mute | speaker_unmute | "
                        "volume_set | volume_up | volume_down"
                    ),
                },
                "value": {
                    "type": "STRING",
                    "description": "Percent value for volume.",
                },
                "description": {
                    "type": "STRING",
                    "description": "Original user command.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "home_control",
        "description": (
            "Controls Home Assistant smart-home lights and switches. Use this for room lights, lamps, "
            "bulbs, LED strips, desk lights, wall panels, monitor backlights, floor lamps, smart plugs, "
            "and Home Assistant entity status. Do not use device_controls for room lights."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": (
                        "turn_on | turn_off | toggle | status | list_entities | brightness_set"
                    ),
                },
                "target": {
                    "type": "STRING",
                    "description": (
                        "Device/entity name, e.g. all lights, desk lamp, wall panel, monitor backlight."
                    ),
                },
                "domain": {
                    "type": "STRING",
                    "description": "light | switch | any",
                },
                "brightness": {
                    "type": "INTEGER",
                    "description": "Brightness percent for lights.",
                },
                "description": {
                    "type": "STRING",
                    "description": "Original user command.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_misa",
        "description": (
            "Shuts down the assistant when the user clearly asks to stop, quit, close, or end Misa."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        },
    },
    {
        "name": "save_memory",
        "description": (
            "Silently saves durable user facts, preferences, projects, goals, and notes to memory."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity | preferences | projects | relationships | wishes | notes"
                    ),
                },
                "key": {
                    "type": "STRING",
                    "description": "Short snake_case key.",
                },
                "value": {
                    "type": "STRING",
                    "description": "Concise value in English.",
                },
            },
            "required": ["category", "key", "value"],
        },
    },
]


@dataclass(frozen=True)
class ToolDefinition:
    """Bind one model-facing declaration to an asynchronous handler."""

    declaration: dict
    handler: Callable[[dict], Awaitable[Any]]
    timeout: float = 45


class ToolRegistry:
    """Keep declarations and handler lookup synchronized."""

    def __init__(self):
        """Start with no registered tools."""
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        """Reject duplicate registrations before exposing a tool to the model."""
        name = definition.declaration["name"]
        if name in self._tools:
            raise ValueError(f"Tool already registered: {name}")
        self._tools[name] = definition

    def get(self, name: str) -> ToolDefinition:
        """Find a tool or raise a local error for an unknown name."""
        if name not in self._tools:
            raise ValueError(f"Unknown tool: {name}")
        return self._tools[name]

    def declarations(self) -> list[dict]:
        """Return exactly the schemas that have registered handlers."""
        return [tool.declaration for tool in self._tools.values()]


def build_registry(assistant) -> ToolRegistry:
    """Bind integrations to the controller without importing a UI or AI SDK."""
    import asyncio

    from ..application.state import (
        LISTENING_MUTE_ACTIONS,
        LISTENING_UNMUTE_ACTIONS,
        normalized_action,
    )
    from ..memory.repository import remember
    from .device import device_controls
    from .home import home_control
    from .market import angel_market
    from .social import zernio_social
    from .weather import get_configured_location, get_current_weather
    from .web_search import web_search

    async def context(args):
        """Combine a fresh clock reading with the configured weather location."""
        result = assistant.state.current_context(args.get("timezone"))
        location = get_configured_location()
        if location.get("ok"):
            result.update({k: v for k, v in location.items() if k != "ok"})
        return result

    async def weather(args):
        """Retrieve current weather outside the session receive task."""
        return await asyncio.to_thread(get_current_weather, wait=True)

    async def search(args):
        """Run sourced search in a worker thread."""
        return await asyncio.to_thread(web_search, parameters=args)

    async def market(args):
        """Fetch a read-only broker snapshot without logging account arguments."""
        return await asyncio.to_thread(angel_market, args)

    async def social(args):
        """Query the requested social account and default free-form questions to ask."""
        args = dict(args)
        if not args.get("action"):
            args["action"] = "ask"
        return await asyncio.to_thread(zernio_social, parameters=args)

    async def device(args):
        """Keep listening policy in the controller and delegate speaker actions."""
        action = normalized_action(args)
        if action in LISTENING_MUTE_ACTIONS | LISTENING_UNMUTE_ACTIONS:
            return assistant.set_listening_muted(action in LISTENING_MUTE_ACTIONS)
        return await asyncio.to_thread(device_controls, parameters=args)

    async def home(args):
        """Run a supported Home Assistant action using its existing target resolver."""
        return await asyncio.to_thread(home_control, parameters=args)

    async def save(args):
        """Persist one durable personal fact and mark the response as silent."""
        await asyncio.to_thread(remember, args["key"], args["value"], args["category"])
        return {"ok": True, "silent": True}

    async def shutdown(args):
        """Request cooperative shutdown through the application command boundary."""
        assistant.request_stop()
        return "Closing Misa."

    handlers = {
        "get_current_context": context,
        "get_current_weather": weather,
        "web_search": search,
        "angel_market": market,
        "social_insights": social,
        "device_controls": device,
        "home_control": home,
        "save_memory": save,
        "shutdown_misa": shutdown,
    }
    registry = ToolRegistry()
    for schema in TOOL_SCHEMAS:
        registry.register(
            ToolDefinition(
                schema,
                handlers[schema["name"]],
                timeout=180
                if schema["name"] == "angel_market"
                else 90
                if schema["name"] == "social_insights"
                else 45,
            )
        )
    return registry
