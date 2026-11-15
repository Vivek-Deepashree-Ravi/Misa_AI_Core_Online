"""Validate tool requests, enforce mute policy, and bound handler execution."""

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any

from ..application.state import (
    LISTENING_MUTE_ACTIONS,
    LISTENING_UNMUTE_ACTIONS,
    normalized_action,
)
from .registry import ToolRegistry

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolResult:
    """A consistent application result independent of the model provider."""

    ok: bool
    data: Any = None
    error: str | None = None
    silent: bool = False

    def payload(self) -> dict:
        """Return the plain JSON-compatible response passed to a provider adapter."""
        return {
            "ok": self.ok,
            "data": self.data,
            "error": self.error,
            "silent": self.silent,
        }


def validate_arguments(value, schema: dict, path: str = "arguments") -> None:
    """Check required keys, declared JSON types, enums, and nested arrays/objects."""
    kind = schema.get("type", "").upper()
    expected = {
        "OBJECT": dict,
        "ARRAY": list,
        "STRING": str,
        "INTEGER": int,
        "NUMBER": (int, float),
        "BOOLEAN": bool,
    }
    if kind in expected and (
        not isinstance(value, expected[kind])
        or kind in {"INTEGER", "NUMBER"}
        and isinstance(value, bool)
    ):
        raise ValueError(f"{path} must have type {kind.lower()}")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path} is not an allowed value")
    if kind == "OBJECT":
        for key in schema.get("required", []):
            if key not in value:
                raise ValueError(f"Missing required argument: {path}.{key}")
        for key, item in value.items():
            if key in schema.get("properties", {}):
                validate_arguments(item, schema["properties"][key], f"{path}.{key}")
    elif kind == "ARRAY":
        for item in value:
            validate_arguments(item, schema.get("items", {}), f"{path}[]")


class ToolExecutor:
    """Apply policy and return structured failures while allowing cancellation."""

    def __init__(self, registry: ToolRegistry, state, concurrency: int = 4):
        """Retain handler metadata and limit simultaneous tool invocations."""
        self.registry = registry
        self.state = state
        self._slots = asyncio.Semaphore(concurrency)

    async def execute(self, name: str, args: dict) -> ToolResult:
        """Validate, authorize, and await a handler within its declared deadline."""
        try:
            tool = self.registry.get(name)
            validate_arguments(args, tool.declaration.get("parameters", {}))
            listening_control = (
                name == "device_controls"
                and normalized_action(args)
                in LISTENING_MUTE_ACTIONS | LISTENING_UNMUTE_ACTIONS
            )
            if self.state.muted and not listening_control:
                return ToolResult(
                    False,
                    error="Assistant listening is muted. Say 'Misa' to wake me up.",
                )

            async def invoke():
                """Include concurrency waiting in the tool's total deadline."""
                async with self._slots:
                    if self.state.muted and not listening_control:
                        return {
                            "ok": False,
                            "error": "Assistant listening is muted. Say 'Misa' to wake me up.",
                        }
                    return await tool.handler(args)

            result = await asyncio.wait_for(invoke(), timeout=tool.timeout)
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except ValueError:
                    pass
            if isinstance(result, dict) and result.get("ok") is False:
                return ToolResult(
                    False,
                    data=result,
                    error=result.get("error", "Tool returned no verified result."),
                )
            return ToolResult(
                True,
                data=result,
                silent=isinstance(result, dict) and bool(result.get("silent")),
            )
        except ValueError as exc:
            return ToolResult(False, error=str(exc))
        except asyncio.TimeoutError:
            return ToolResult(
                False, error=f"Tool '{name}' timed out; completion is unverified."
            )
        except Exception as exc:
            # Provider errors may contain credentials; log only their class.
            log.warning("Tool %s failed: %s", name, type(exc).__name__)
            return ToolResult(
                False, error=f"Tool '{name}' failed; no verified result is available."
            )
