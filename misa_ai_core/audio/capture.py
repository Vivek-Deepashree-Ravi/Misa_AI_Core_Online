"""Capture microphone audio independently of the UI and AI vendor."""

import asyncio

from .resampling import (
    CHANNELS,
    CHUNK_SIZE,
    SEND_SAMPLE_RATE,
    AudioSettings,
    PCMResampler,
)


class AudioCapture:
    """Capture mono PCM while assistant playback is inactive."""

    def __init__(self, settings: AudioSettings, stream_factory=None):
        """Accept device configuration and an optional test stream factory."""
        self.settings = settings
        self.stream_factory = stream_factory

    async def run(self, state, queue: asyncio.Queue) -> None:
        """Capture and resample audio into a bounded queue on the asyncio thread."""
        factory = self.stream_factory
        if factory is None:
            import sounddevice

            factory = sounddevice.InputStream
        loop = asyncio.get_running_loop()
        resampler = PCMResampler(self.settings.input_rate, SEND_SAMPLE_RATE)

        def enqueue(data: bytes):
            """Drop the oldest queued input if capture outruns network delivery."""
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(data)

        def callback(indata, frames, time_info, status):
            """Send resampled microphone data across the audio callback boundary."""
            if not state.is_speaking():
                loop.call_soon_threadsafe(enqueue, resampler.convert(indata.tobytes()))

        with factory(
            device=self.settings.input_device,
            samplerate=self.settings.input_rate,
            channels=CHANNELS,
            dtype="int16",
            blocksize=max(
                1, int(CHUNK_SIZE * self.settings.input_rate / SEND_SAMPLE_RATE)
            ),
            callback=callback,
        ):
            print("[Audio] Mic stream open", flush=True)
            await asyncio.Future()
