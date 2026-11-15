"""Verify laptop audio routing without changing the host's audio state."""

import subprocess
import unittest
from unittest.mock import call, patch

from misa_ai_core.tools import device


class DeviceControlTests(unittest.TestCase):
    """Exercise audio arguments, removed device actions, and failure handling."""

    def test_volume_uses_default_sink_and_inherited_environment(self):
        """Keep audio server selection in the caller's environment."""
        with patch.object(device.subprocess, "run") as run:
            result = device.device_controls({"action": "volume_set", "value": "150"})
        self.assertEqual(result, "Volume set to 100%.")
        self.assertEqual(
            [entry.args[0] for entry in run.call_args_list],
            [
                ["pactl", "set-sink-volume", "@DEFAULT_SINK@", "100%"],
                ["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"],
            ],
        )
        for entry in run.call_args_list:
            self.assertTrue(entry.kwargs["check"])
            self.assertNotIn("env", entry.kwargs)
            self.assertNotIn("shell", entry.kwargs)

    def test_relative_volume_and_speaker_mute(self):
        """Route supported aliases to the default output."""
        with patch.object(device, "_run_audio") as run:
            device.device_controls({"action": "volume-down"})
            device.device_controls({"action": "speaker mute"})
            device.device_controls({"action": "speaker_unmute"})
        self.assertEqual(
            run.call_args_list,
            [
                call("set-sink-volume", "@DEFAULT_SINK@", "-10%"),
                call("set-sink-mute", "@DEFAULT_SINK@", "0"),
                call("set-sink-mute", "@DEFAULT_SINK@", "1"),
                call("set-sink-mute", "@DEFAULT_SINK@", "0"),
            ],
        )

    def test_removed_appliance_actions_do_not_run_commands(self):
        """Reject obsolete fixed-speaker and brightness actions."""
        with patch.object(device.subprocess, "run") as run:
            for action in ("connect_era300", "brightness_set", "brightness_up"):
                result = device.device_controls({"action": action})
                self.assertIn("Unknown laptop control", result)
            run.assert_not_called()

    def test_audio_failures_do_not_report_success(self):
        """Convert missing tools, timeouts, and command errors into clear failures."""
        errors = [
            FileNotFoundError(),
            subprocess.TimeoutExpired("pactl", 5),
            subprocess.CalledProcessError(1, "pactl"),
        ]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                with patch.object(device.subprocess, "run", side_effect=error):
                    with self.assertRaises(RuntimeError):
                        device.device_controls({"action": "speaker_mute"})


if __name__ == "__main__":
    unittest.main()
