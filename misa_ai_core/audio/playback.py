"""Play assistant PCM using the laptop's configured audio output."""

import asyncio

from .resampling import (
    CHANNELS,
    CHUNK_SIZE,
    RECEIVE_SAMPLE_RATE,
    AudioSettings,
    PCMResampler,
)


class AudioPlayback:
    """Consume queued audio and publish actual playback activity."""

    def __init__(self, settings: AudioSettings, stream_factory=None):
        """Accept output configuration and an optional test stream factory."""
        self.settings = settings
        self.stream_factory = stream_factory

    async def run(self, state, queue: asyncio.Queue, set_speaking) -> None:
        """Resample and play output, closing the stream on session cancellation."""
        factory = self.stream_factory
        if factory is None:
            import sounddevice

            factory = sounddevice.RawOutputStream
        resampler = PCMResampler(RECEIVE_SAMPLE_RATE, self.settings.output_rate)
        stream = factory(
            device=self.settings.output_device,
            samplerate=self.settings.output_rate,
            channels=CHANNELS,
            dtype="int16",
            blocksize=max(
                1, int(CHUNK_SIZE * self.settings.output_rate / RECEIVE_SAMPLE_RATE)
            ),
        )
        try:
            stream.start()
            print("[Audio] Playback started", flush=True)
            while True:
                item = await queue.get()
                chunk, allow_muted = item if (
                    isinstance(item, tuple) and len(item) == 2
                    and isinstance(item[1], bool)
                ) else (item, False)
                if state.muted and not allow_muted:
                    continue
                set_speaking(True)
                while True:
                    write = asyncio.create_task(
                        asyncio.to_thread(stream.write, resampler.convert(chunk))
                    )
                    try:
                        await asyncio.shield(write)
                    except asyncio.CancelledError:
                        await write
                        raise
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=0.18)
                    except asyncio.TimeoutError:
                        break
                    chunk, allow_muted = item if (
                        isinstance(item, tuple) and len(item) == 2
                        and isinstance(item[1], bool)
                    ) else (item, False)
                    if state.muted and not allow_muted:
                        break
                set_speaking(False)
        finally:
            set_speaking(False)
            try:
                stream.stop()
            finally:
                stream.close()
