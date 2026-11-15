"""Stateful PCM conversion and laptop audio configuration."""

from dataclasses import dataclass

from ..config.settings import get_secret

SEND_SAMPLE_RATE = 16000
RECEIVE_SAMPLE_RATE = 24000
CHANNELS = 1
CHUNK_SIZE = 1024


def audio_device(value: str):
    """Resolve a configured audio device as a name, index, or system default."""
    value = value.strip()
    if not value or value.lower() == "default":
        return None
    return int(value) if value.isdigit() else value


@dataclass(frozen=True)
class AudioSettings:
    """Device names and sample rates shared by capture and playback."""

    input_device: str | int | None = "pulse"
    output_device: str | int | None = "pulse"
    input_rate: int = 48000
    output_rate: int = 48000

    @classmethod
    def load(cls):
        """Read device options from the same configuration as provider settings."""
        return cls(
            input_device=audio_device(get_secret("MISA_INPUT_DEVICE", "pulse")),
            output_device=audio_device(get_secret("MISA_OUTPUT_DEVICE", "pulse")),
            input_rate=int(get_secret("MISA_INPUT_DEVICE_RATE", "48000")),
            output_rate=int(get_secret("MISA_OUTPUT_DEVICE_RATE", "48000")),
        )


class PCMResampler:
    """Preserve converter state across successive 16-bit mono PCM chunks."""

    def __init__(self, source_rate: int, target_rate: int):
        """Set sample rates and initialize an empty conversion history."""
        self.source_rate = source_rate
        self.target_rate = target_rate
        self._state = None

    def convert(self, data: bytes) -> bytes:
        """Return PCM at the target rate; equal-rate chunks pass through unchanged."""
        if self.source_rate == self.target_rate:
            return data
        import audioop

        data, self._state = audioop.ratecv(
            data, 2, CHANNELS, self.source_rate, self.target_rate, self._state
        )
        return data
