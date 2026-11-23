"""Cover API selection and safe diagnostics without network requests."""

import io
import json
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

from misa_ai_core.application.session import _failure_details
from misa_ai_core.providers import gemini_search
from misa_ai_core.tools.web_search import web_search


class SearchClientTests(unittest.TestCase):
    """Keep search and helper generation independent of SDK version defaults."""

    def test_search_uses_current_default_and_honors_model_override(self):
        """Use an available model while retaining explicit deployment settings."""
        for override in (None, "custom-search-model"):
            with self.subTest(override=override):
                client = Mock()
                sdk = SimpleNamespace(Client=Mock(return_value=client))
                with (
                    patch.dict("sys.modules", {"google": SimpleNamespace(genai=sdk)}),
                    patch.object(
                        gemini_search, "require_secret", return_value="test-key"
                    ),
                    patch.object(
                        gemini_search,
                        "get_secret",
                        side_effect=lambda key, default: (
                            override
                            if key == "GEMINI_SEARCH_MODEL" and override
                            else default
                        ),
                    ),
                    patch.object(
                        gemini_search, "_grounded_result", return_value={"ok": True}
                    ),
                ):
                    gemini_search.grounded_search("test query", "search", None)
                self.assertEqual(
                    client.models.generate_content.call_args.kwargs["model"],
                    override or "gemini-3.8-flash",
                )
                client.close.assert_called_once()

    def test_both_clients_explicitly_select_beta_and_close_on_failure(self):
        """An SDK upgrade must not silently change these requests to v1."""
        for operation in (
            lambda: gemini_search.grounded_search("test query", "search", None),
            lambda: gemini_search.generate_text("test prompt"),
        ):
            with self.subTest(operation=operation):
                client = Mock()
                client.models.generate_content.side_effect = RuntimeError("unavailable")
                sdk = SimpleNamespace(Client=Mock(return_value=client))
                with (
                    patch.dict("sys.modules", {"google": SimpleNamespace(genai=sdk)}),
                    patch.object(
                        gemini_search, "require_secret", return_value="test-key"
                    ),
                    self.assertRaises(RuntimeError),
                ):
                    operation()
                self.assertEqual(
                    sdk.Client.call_args.kwargs["http_options"],
                    {"api_version": "v1beta", "timeout": 20000},
                )
                client.close.assert_called_once()


class SearchDiagnosticTests(unittest.TestCase):
    """Distinguish model availability and quota failures without error bodies."""

    def test_provider_status_survives_fallback_failure_without_secrets(self):
        """Record HTTP codes and useful hints even if the fallback also fails."""
        for code, hint in ((404, "availability"), (429, "quota")):
            with self.subTest(code=code):
                failure = RuntimeError("private-api-key")
                failure.code = code
                output = io.StringIO()
                with (
                    patch(
                        "misa_ai_core.tools.web_search.grounded_search",
                        side_effect=failure,
                    ),
                    patch(
                        "misa_ai_core.tools.web_search._ddg_search",
                        side_effect=RuntimeError,
                    ),
                    redirect_stdout(output),
                ):
                    result = json.loads(web_search({"query": "test query"}))
                self.assertFalse(result["ok"])
                self.assertIn(f"HTTP {code}", result["attempts"][0])
                self.assertIn(hint, result["attempts"][0])
                self.assertIn(f"HTTP {code}", output.getvalue())
                self.assertNotIn(
                    "private-api-key", output.getvalue() + json.dumps(result)
                )


class SessionDiagnosticTests(unittest.TestCase):
    """Keep nested reconnect failures actionable without exposing error text."""

    def test_nested_failures_include_types_and_locations_without_secrets(self):
        """Unwrap TaskGroup failures and retain their original failure location."""
        try:
            raise ConnectionError("https://example.test/?key=private-api-key")
        except ConnectionError as exc:
            failure = ExceptionGroup(
                "private group message",
                [ExceptionGroup("nested", [exc]), TimeoutError("private timeout")],
            )
        details = _failure_details(failure)
        self.assertIn("ConnectionError at", details)
        self.assertIn("test_search_diagnostics.py:", details)
        self.assertIn("TimeoutError", details)
        self.assertNotIn("private", details)
        self.assertNotIn("example.test", details)


if __name__ == "__main__":
    unittest.main()
