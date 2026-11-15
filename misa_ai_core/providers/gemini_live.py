"""Translate Gemini Live SDK objects at the application boundary."""

from contextlib import asynccontextmanager

from ..config.settings import get_secret, require_secret
from .contracts import LiveEvent, ToolCall


class GeminiConnection:
    """Adapt an open Gemini SDK session to the live connection contract."""

    def __init__(self, session, types):
        """Retain the SDK session and its value constructors."""
        self.session = session
        self.types = types

    async def send_audio(self, pcm: bytes) -> None:
        """Send a raw mono PCM input chunk at Gemini's required sample rate."""
        await self.session.send_realtime_input(
            audio=self.types.Blob(data=pcm, mime_type="audio/pcm;rate=16000")
        )

    async def send_text(self, text: str) -> None:
        """Send a complete text turn without exposing SDK objects to callers."""
        await self.session.send_client_content(
            turns=[self.types.Content(role="user", parts=[self.types.Part(text=text)])],
            turn_complete=True,
        )

    async def send_tool_results(self, results: list[tuple[ToolCall, dict]]) -> None:
        """Associate application tool results with their Gemini function calls."""
        await self.session.send_tool_response(
            function_responses=[
                self.types.FunctionResponse(id=call.id, name=call.name, response=result)
                for call, result in results
            ]
        )

    async def receive(self):
        """Normalize Gemini audio, text, function calls, and reconnect notices."""
        while True:
            received = False
            async for response in self.session.receive():
                received = True
                content = response.server_content
                tool_call = response.tool_call
                yield LiveEvent(
                    audio=response.data,
                    input_text=(content.input_transcription.text or "")
                    if content and content.input_transcription
                    else "",
                    output_text=(content.output_transcription.text or "")
                    if content and content.output_transcription
                    else "",
                    turn_complete=bool(content and content.turn_complete),
                    tool_calls=tuple(
                        ToolCall(id=call.id, name=call.name, args=dict(call.args or {}))
                        for call in (tool_call.function_calls if tool_call else [])
                    ),
                    reconnect=bool(getattr(response, "go_away", None)),
                )
            if not received:
                raise ConnectionError("Gemini receive stream closed")


class GeminiLiveProvider:
    """Create Gemini voice sessions only when the application starts connecting."""

    @asynccontextmanager
    async def connect(self, instructions: str, declarations: list[dict]):
        """Open and close a configured Gemini session and its HTTP clients."""
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=require_secret("GEMINI_API_KEY"),
            http_options={"api_version": "v1beta"},
        )
        try:
            async with client.aio.live.connect(
                model=get_secret("GEMINI_LIVE_MODEL", "gemini-3.1-flash-live-preview"),
                config=build_config(instructions, declarations, types),
            ) as session:
                yield GeminiConnection(session, types)
        finally:
            try:
                await client.aio.aclose()
            finally:
                client.close()


def build_config(instructions: str, declarations: list[dict], types):
    """Translate application instructions into Gemini Live SDK settings."""
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        output_audio_transcription={},
        input_audio_transcription={},
        thinking_config=types.ThinkingConfig(
            include_thoughts=False,
            thinking_level=types.ThinkingLevel.MINIMAL,
        ),
        system_instruction=instructions,
        tools=[{"function_declarations": declarations}],
        session_resumption=types.SessionResumptionConfig(),
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Leda")
            )
        ),
    )
