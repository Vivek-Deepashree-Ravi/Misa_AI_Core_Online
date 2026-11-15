"""Validate optional runtime dependencies when installed in the Docker image."""

import importlib.util
import unittest
from unittest.mock import Mock

from misa_ai_core.providers.gemini_live import build_config
from misa_ai_core.tools.registry import build_registry


class ContainerDependencyTests(unittest.TestCase):
    """Exercise SDK and Qt imports without making requests or opening a window."""

    def test_gemini_live_configuration_accepts_registered_tools(self):
        """Check that declarations still validate against the installed Google SDK."""
        try:
            from google.genai import types
        except ImportError:
            self.skipTest("Google Gen AI SDK is installed in the application image")
        config = build_config(
            "Test instructions", build_registry(Mock()).declarations(), types
        )
        self.assertEqual(config.system_instruction, "Test instructions")
        self.assertEqual(len(config.tools[0].function_declarations), 9)

    def test_qt_window_and_bridge_import_without_application_start(self):
        """Verify the separated Qt modules while keeping GUI startup explicit."""
        if importlib.util.find_spec("PyQt6") is None:
            self.skipTest("PyQt6 is installed in the application image")
        from misa_ai_core.display.bridge import MisaBridge
        from misa_ai_core.display.window import INDEX_FILE, MisaUI

        self.assertTrue(INDEX_FILE.exists())
        self.assertTrue(callable(MisaBridge))
        self.assertTrue(callable(MisaUI))


if __name__ == "__main__":
    unittest.main()
