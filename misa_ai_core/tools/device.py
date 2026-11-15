"""Control the current Linux laptop's default PulseAudio/PipeWire audio output."""

import subprocess


def _run_audio(*arguments: str) -> None:
    """Run pactl using the current audio environment and report command failures."""
    try:
        subprocess.run(
            ["pactl", *arguments],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except FileNotFoundError:
        raise RuntimeError("Audio control requires pactl (pulseaudio-utils).") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("Laptop audio control timed out.") from None
    except subprocess.CalledProcessError:
        raise RuntimeError(
            "Laptop audio control failed. Check the PulseAudio/PipeWire connection."
        ) from None


def _set_volume(value: int) -> str:
    """Clamp the requested volume and apply it to the laptop's default output."""
    value = max(0, min(100, int(value)))
    _run_audio("set-sink-volume", "@DEFAULT_SINK@", f"{value}%")
    _run_audio("set-sink-mute", "@DEFAULT_SINK@", "0")
    return f"Volume set to {value}%."


def _volume_delta(delta: int) -> str:
    """Adjust the default output volume by a relative percentage and unmute it."""
    _run_audio("set-sink-volume", "@DEFAULT_SINK@", f"{delta:+d}%")
    _run_audio("set-sink-mute", "@DEFAULT_SINK@", "0")
    return "Volume adjusted."


def _mute(value: bool) -> str:
    """Set the default output's speaker mute state."""
    _run_audio("set-sink-mute", "@DEFAULT_SINK@", "1" if value else "0")
    return "Muted." if value else "Unmuted."


def device_controls(parameters: dict | None = None, player=None, **_) -> str:
    """Dispatch laptop audio actions; listening mode is handled by the runtime."""
    params = parameters or {}
    action = (
        str(params.get("action") or "")
        .lower()
        .strip()
        .replace("-", "_")
        .replace(" ", "_")
    )
    if player and hasattr(player, "write_log"):
        player.write_log(f"[Device] {action}")

    if action in {"volume_set", "set_volume"}:
        value = params.get("value")
        return _set_volume(int(value if value is not None else 45))
    if action in {"volume_up", "louder"}:
        return _volume_delta(10)
    if action in {"volume_down", "quieter"}:
        return _volume_delta(-10)
    if action in {"mute", "speaker_mute", "mute_speaker", "volume_mute"}:
        return _mute(True)
    if action in {"unmute", "speaker_unmute", "unmute_speaker", "volume_unmute"}:
        return _mute(False)
    return "Unknown laptop control. Try volume, speaker mute, or speaker unmute."
