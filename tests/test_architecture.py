"""Exercise module boundaries and lifecycle behavior without hardware or API calls."""

import asyncio
import importlib
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from misa_ai_core.application import state as state_module
from misa_ai_core.application.assistant import Assistant
from misa_ai_core.application.events import (
    MessageAdded,
    MutedChanged,
    ShutdownRequested,
    ToggleMute,
)
from misa_ai_core.application.session import SessionManager
from misa_ai_core.application.state import AssistantState
from misa_ai_core.audio.capture import AudioCapture
from misa_ai_core.audio.playback import AudioPlayback
from misa_ai_core.audio.resampling import AudioSettings
from misa_ai_core.config.settings import BASE_DIR
from misa_ai_core.memory.repository import MEMORY_PATH
from misa_ai_core.providers.contracts import LiveEvent, ToolCall
from misa_ai_core.providers.gemini_live import GeminiConnection
from misa_ai_core.tools.executor import ToolExecutor
from misa_ai_core.tools.registry import ToolDefinition, ToolRegistry, build_registry


class ArchitectureTests(unittest.TestCase):
    """Keep project paths and optional dependencies independent of file moves."""

    def test_persistent_paths_still_point_to_project_mounts(self):
        """Preserve Docker's host-data directories after moving package modules."""
        self.assertEqual(BASE_DIR, Path(__file__).resolve().parents[1])
        self.assertEqual(MEMORY_PATH, BASE_DIR / "memory" / "long_term.json")
        self.assertEqual(
            state_module.STATE_FILE, BASE_DIR / "runtime" / "listening_state.json"
        )

    def test_backend_imports_do_not_construct_provider_clients(self):
        """Allow tooling and tests to import application modules without credentials."""
        with patch(
            "misa_ai_core.config.settings.require_secret",
            side_effect=AssertionError("eager key access"),
        ):
            for module in (
                "bootstrap",
                "providers.openrouter",
                "providers.gemini_live",
                "memory.extraction",
            ):
                importlib.reload(importlib.import_module("misa_ai_core." + module))

    def test_registry_has_handlers_for_every_exposed_schema(self):
        """Keep model declarations and actual dispatch in one registry."""
        registry = build_registry(Mock())
        self.assertEqual(len(registry.declarations()), 18)
        for declaration in registry.declarations():
            self.assertTrue(callable(registry.get(declaration["name"]).handler))
        self.assertIn("device_controls", {d["name"] for d in registry.declarations()})
        self.assertIn("file_agent", {d["name"] for d in registry.declarations()})
        self.assertIn("task_history", {d["name"] for d in registry.declarations()})
        self.assertIn("gmail_agent", {d["name"] for d in registry.declarations()})
        self.assertIn("whatsapp_agent", {d["name"] for d in registry.declarations()})
        self.assertIn("browser_agent", {d["name"] for d in registry.declarations()})


class ExecutorTests(unittest.IsolatedAsyncioTestCase):
    """Check validation, suppression policy, errors, and cancellation contracts."""

    def registry(self, name, handler, parameters=None, timeout=1):
        """Build a focused tool registry with no external integrations."""
        registry = ToolRegistry()
        registry.register(
            ToolDefinition(
                {"name": name, "parameters": parameters or {"type": "OBJECT"}},
                handler,
                timeout,
            )
        )
        return registry

    async def test_invalid_arguments_never_reach_handler(self):
        """Reject missing keys and boolean values masquerading as integers."""
        handler = AsyncMock()
        schema = {
            "type": "OBJECT",
            "required": ["days"],
            "properties": {"days": {"type": "INTEGER"}},
        }
        executor = ToolExecutor(
            self.registry("sample", handler, schema), AssistantState()
        )
        for args in ({}, {"days": True}, {"days": "3"}):
            self.assertFalse((await executor.execute("sample", args)).ok)
        handler.assert_not_awaited()

    async def test_muted_policy_allows_only_listening_controls(self):
        """Preserve wake controls without allowing ordinary actions while muted."""
        handler = AsyncMock(return_value="ok")
        executor = ToolExecutor(
            self.registry("device_controls", handler), AssistantState(muted=True)
        )
        self.assertFalse(
            (await executor.execute("device_controls", {"action": "volume_up"})).ok
        )
        self.assertTrue(
            (
                await executor.execute(
                    "device_controls", {"action": "listening_unmute"}
                )
            ).ok
        )
        self.assertEqual(handler.await_count, 1)

    async def test_timeout_cancels_coroutine(self):
        """End overdue async work and return an explicit unverified outcome."""
        cancelled = asyncio.Event()

        async def slow(args):
            """Record cancellation of a blocked integration coroutine."""
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        executor = ToolExecutor(
            self.registry("slow", slow, timeout=0.01), AssistantState()
        )
        result = await executor.execute("slow", {})
        self.assertFalse(result.ok)
        self.assertIn("timed out", result.error)
        self.assertTrue(cancelled.is_set())

    async def test_json_failure_is_structured_and_unknown_tool_is_rejected(self):
        """Retain source failure metadata without nesting JSON strings."""
        handler = AsyncMock(
            return_value='{"ok":false,"sources":[],"error":"Unavailable"}'
        )
        executor = ToolExecutor(self.registry("search", handler), AssistantState())
        result = await executor.execute("search", {})
        self.assertFalse(result.ok)
        self.assertEqual(result.data["sources"], [])
        self.assertFalse((await executor.execute("unknown", {})).ok)

    async def test_unexpected_errors_do_not_expose_provider_secrets(self):
        """Suppress raw exception text in model-facing error results."""
        handler = AsyncMock(side_effect=RuntimeError("private-api-key"))
        result = await ToolExecutor(
            self.registry("sample", handler), AssistantState()
        ).execute("sample", {})
        self.assertNotIn("private-api-key", str(result.payload()))

    async def test_whatsapp_error_returns_actionable_sanitized_reason(self):
        class WhatsAppError(RuntimeError):
            pass

        handler = AsyncMock(side_effect=WhatsAppError(
            "Set WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID to connect WhatsApp."
        ))
        result = await ToolExecutor(
            self.registry("whatsapp_agent", handler), AssistantState()
        ).execute("whatsapp_agent", {})
        self.assertFalse(result.ok)
        self.assertIn("WHATSAPP_ACCESS_TOKEN", result.error)


class ApplicationTests(unittest.IsolatedAsyncioTestCase):
    """Test user commands, ongoing receive work, reconnect, and cooperative exit."""

    def setUp(self):
        """Isolate listening writes from the user's real runtime directory."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        state_file = patch.object(
            state_module, "STATE_FILE", Path(temporary.name) / "state.json"
        )
        state_file.start()
        self.addCleanup(state_file.stop)
        self.events = []
        self.presentation = SimpleNamespace(publish=self.events.append)

    def assistant(self, sessions=None, capture=None, playback=None):
        """Create a controller with injected service doubles."""
        return Assistant(
            AssistantState(startup_briefing_done=True),
            self.presentation,
            sessions,
            capture,
            playback,
        )

    async def test_interface_mute_is_persisted_and_published(self):
        """Route interface controls through the same state transition as CLI controls."""
        assistant = self.assistant()
        processing = asyncio.create_task(assistant._process_commands())
        assistant._commands.put_nowait(ToggleMute())
        await asyncio.sleep(0)
        self.assertTrue(assistant.state.muted)
        self.assertTrue(state_module.get_listening_muted())
        self.assertIn(MutedChanged(True), self.events)
        processing.cancel()
        await asyncio.gather(processing, return_exceptions=True)

    async def test_receive_continues_while_tool_is_running(self):
        """Process a transcript while a model-requested integration is blocked."""
        assistant = self.assistant()
        started, release = asyncio.Event(), asyncio.Event()

        async def handler(args):
            """Hold the tool so incoming conversation work can be observed."""
            started.set()
            await release.wait()
            return "done"

        registry = ToolRegistry()
        registry.register(
            ToolDefinition({"name": "slow", "parameters": {"type": "OBJECT"}}, handler)
        )
        assistant.executor = ToolExecutor(registry, assistant.state)

        async def receive():
            """Yield a tool request followed by an unrelated incoming transcript."""
            yield LiveEvent(tool_calls=(ToolCall("1", "slow"),))
            await started.wait()
            yield LiveEvent(output_text="Still responsive", turn_complete=True)
            await asyncio.Future()

        connection = SimpleNamespace(receive=receive, send_tool_results=AsyncMock())
        assistant.connection = connection
        async with asyncio.TaskGroup() as tasks:
            receiver = tasks.create_task(assistant._receive(connection, tasks))
            await asyncio.wait_for(started.wait(), 1)
            await asyncio.sleep(0)
            self.assertIn(MessageAdded("misa", "Still responsive"), self.events)
            release.set()
            receiver.cancel()
        connection.send_tool_results.assert_awaited_once()

    async def test_obsolete_session_does_not_receive_tool_result(self):
        """Discard results if a reconnect replaces the request's connection."""
        assistant = self.assistant()
        old = SimpleNamespace(send_tool_results=AsyncMock())
        assistant.connection = object()
        assistant.executor = SimpleNamespace(
            execute=AsyncMock(
                return_value=SimpleNamespace(payload=lambda: {"ok": True})
            )
        )
        await assistant._execute_calls(
            old, [ToolCall("1", "sample")], assistant._generation
        )
        old.send_tool_results.assert_not_awaited()

    async def test_reconnect_and_shutdown_close_all_session_tasks(self):
        """Cancel capture/playback and release both failed and active connections."""
        connected = asyncio.Event()
        closed = []
        attempts = 0

        async def receive():
            """Hold a working session open until the controller is stopped."""
            connected.set()
            await asyncio.Future()
            yield LiveEvent()

        @asynccontextmanager
        async def connect(instructions, declarations):
            """Fail once, then expose a fake live connection."""
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ConnectionError("temporary")
            try:
                yield SimpleNamespace(receive=receive, send_audio=AsyncMock())
            finally:
                closed.append(attempts)

        stopped = []

        async def audio(*args):
            """Record cleanup of each supervised audio task."""
            try:
                await asyncio.Future()
            finally:
                stopped.append(True)

        assistant = self.assistant(
            SessionManager(SimpleNamespace(connect=connect), 0),
            SimpleNamespace(run=audio),
            SimpleNamespace(run=audio),
        )
        running = asyncio.create_task(assistant.run())
        await asyncio.wait_for(connected.wait(), 1)
        assistant.request_stop()
        await asyncio.wait_for(running, 1)
        self.assertEqual(attempts, 2)
        self.assertEqual(closed, [2])
        self.assertEqual(len(stopped), 2)
        self.assertIsNone(assistant.connection)
        self.assertFalse(assistant.state.connected)
        self.assertTrue(
            any(isinstance(event, ShutdownRequested) for event in self.events)
        )


class AudioTests(unittest.IsolatedAsyncioTestCase):
    """Keep audio behavior testable without sounddevice or physical devices."""

    async def test_capture_respects_speaking_and_closes_on_cancel(self):
        """Gate capture during playback and release the input context on shutdown."""
        factory = Mock()
        stream = factory.return_value
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock()
        state, queue = AssistantState(), asyncio.Queue(maxsize=1)
        capture = AudioCapture(AudioSettings(input_rate=16000), factory)
        task = asyncio.create_task(capture.run(state, queue))
        await asyncio.sleep(0)
        callback = factory.call_args.kwargs["callback"]
        callback(SimpleNamespace(tobytes=lambda: b"pcm"), 0, None, None)
        self.assertEqual(await asyncio.wait_for(queue.get(), 1), b"pcm")
        state.set_speaking(True)
        callback(SimpleNamespace(tobytes=lambda: b"ignored"), 0, None, None)
        await asyncio.sleep(0)
        self.assertTrue(queue.empty())
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        stream.__exit__.assert_called_once()

    async def test_playback_releases_stream_after_cancel(self):
        """Close output resources even when the session ends between chunks."""
        stream = Mock()
        queue = asyncio.Queue()
        queue.put_nowait(b"pcm")
        task = asyncio.create_task(
            AudioPlayback(
                AudioSettings(output_rate=24000), Mock(return_value=stream)
            ).run(AssistantState(), queue, Mock())
        )
        for _ in range(100):
            if stream.write.called:
                break
            await asyncio.sleep(0.001)
        self.assertTrue(stream.write.called)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        stream.stop.assert_called_once()
        stream.close.assert_called_once()

    async def test_provider_adapter_keeps_sdk_values_out_of_application(self):
        """Wrap raw audio and text only inside the Gemini adapter."""
        session = SimpleNamespace(
            send_realtime_input=AsyncMock(), send_client_content=AsyncMock()
        )
        types = SimpleNamespace(
            Blob=lambda **kw: kw, Content=lambda **kw: kw, Part=lambda **kw: kw
        )
        connection = GeminiConnection(session, types)
        await connection.send_audio(b"pcm")
        await connection.send_text("hello")
        self.assertEqual(
            session.send_realtime_input.call_args.kwargs["audio"]["data"], b"pcm"
        )
        self.assertTrue(session.send_client_content.call_args.kwargs["turn_complete"])

    async def test_closed_provider_stream_requests_reconnect(self):
        """Avoid a busy loop when the SDK ends reception without a final event."""

        async def receive():
            """Represent a closed SDK receiver."""
            if False:
                yield

        connection = GeminiConnection(SimpleNamespace(receive=receive), None)
        with self.assertRaises(ConnectionError):
            await anext(connection.receive())


if __name__ == "__main__":
    unittest.main()
