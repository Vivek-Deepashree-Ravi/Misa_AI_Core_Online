"""Offline tests for Gmail, browser boundaries, task history, and screen control."""

import base64
import importlib.util
import tempfile
import unittest
from email import message_from_bytes
from pathlib import Path
from unittest.mock import patch

from misa_ai_core.agents import browser, gmail, history
from misa_ai_core.tools import desktop


class GmailAgentTests(unittest.TestCase):
    def test_read_body_decodes_gmail_base64url(self):
        encoded = base64.urlsafe_b64encode(b"Hello Misa").decode().rstrip("=")
        self.assertEqual(gmail._decode_body({"body": {"data": encoded}}), "Hello Misa")

    def test_mime_message_supports_recipients_and_body(self):
        result = gmail._email_message("boss@example.com", "Done", "Project complete", cc="reviewer@example.com")
        parsed = message_from_bytes(base64.urlsafe_b64decode(result["raw"] + "=="))
        self.assertEqual(parsed["To"], "boss@example.com")
        self.assertEqual(parsed["Cc"], "reviewer@example.com")
        self.assertIn("Project complete", parsed.get_payload(decode=True).decode())

    def test_send_requires_explicit_confirmation_and_reports_message_id(self):
        with patch.object(gmail, "_api") as api:
            pending = gmail.send("boss@example.com", "Done", "Ready", False)
            self.assertEqual(pending["status"], "waiting_approval")
            api.assert_not_called()
            api.return_value = {"id": "msg-1", "threadId": "thread-1"}
            sent = gmail.send("boss@example.com", "Done", "Ready", True)
        self.assertEqual(sent["status"], "accepted_by_gmail")
        self.assertEqual(sent["message_id"], "msg-1")

    def test_primary_recipient_cannot_be_empty(self):
        with self.assertRaises(ValueError):
            gmail._email_message("", "Subject", "Body", cc="cc@example.com")


class BrowserAgentTests(unittest.TestCase):
    def test_cdp_endpoint_requires_loopback_and_port(self):
        with patch.object(browser, "get_secret", return_value="http://127.0.0.1:9222"):
            self.assertEqual(browser._endpoint(), "http://127.0.0.1:9222")
        for value in ("https://example.com:9222", "http://localhost", "ftp://127.0.0.1:9222"):
            with self.subTest(value=value), patch.object(browser, "get_secret", return_value=value):
                with self.assertRaises(ValueError):
                    browser._endpoint()


class HistoryTests(unittest.TestCase):
    def test_records_status_without_arguments_or_message_bodies(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        with patch.object(history, "DB_PATH", Path(temporary.name) / "history.sqlite3"):
            task_id = history.start("email", "gmail_agent")
            history.finish(task_id, "completed", "Tool action completed.")
            self.assertEqual(history.get(task_id)["status"], "completed")
            self.assertEqual(history.list_runs()[0]["action"], "gmail_agent")
            self.assertNotIn("body", history.get(task_id))


class DesktopAgentTests(unittest.TestCase):
    def test_enter_and_go_back_use_x11_keysyms(self):
        with patch.object(desktop, "_run") as run:
            self.assertTrue(desktop.desktop_control({"action": "enter"})["ok"])
            self.assertTrue(desktop.desktop_control({"action": "go_back"})["ok"])
        self.assertEqual(run.call_args_list[0].args, ("key", "Return"))
        self.assertEqual(run.call_args_list[1].args, ("key", "alt+Left"))

    def test_preview_captures_and_encodes_desktop(self):
        class Image:
            def thumbnail(self, _size):
                return None

            def convert(self, _mode):
                return self

            def save(self, target, **_options):
                target.write(b"jpeg")

        with patch.object(desktop.ImageGrab, "grab", return_value=Image()), \
             patch.object(desktop, "_run", side_effect=["7", "Editor", "1920 1080"]):
            result = desktop.screen_preview()
        self.assertTrue(result["ok"])
        self.assertEqual(result["active_window"], "Editor")
        self.assertEqual(base64.b64decode(result["jpeg_base64"]), b"jpeg")

    def test_active_window_falls_back_to_x_input_focus(self):
        with patch.object(desktop, "_run", side_effect=[
            RuntimeError("No EWMH active window"), "7", "Misa"
        ]) as run:
            self.assertEqual(desktop._active_window(), ("7", "Misa"))
        self.assertEqual(run.call_args_list[1].args, ("getwindowfocus",))

    def test_browser_search_is_one_verified_chrome_action(self):
        with patch.object(desktop, "_ensure_chrome", return_value="Google Chrome"), \
             patch.object(desktop, "_active_window", return_value=("7", "Google Chrome")), \
             patch.object(desktop, "_screen_text", side_effect=[
                 ((1920, 1080), [{"text": "https://www.google.com/search?q=OpenUltron", "x": 1, "y": 2, "box": [0, 0, 2, 2]}]),
                 ((1920, 1080), [{"text": "Search results", "x": 1, "y": 2, "box": [0, 0, 2, 2]}]),
             ]), \
             patch.object(desktop, "_run") as run, \
             patch.object(desktop.time, "sleep"):
            result = desktop.desktop_control({"action": "browser_search", "query": "OpenUltron Pilot"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "browser_search")
        self.assertIn("Search results", result["screen_text"])
        self.assertEqual(run.call_args_list[0].args, ("key", "ctrl+l"))
        self.assertIn("google.com/search?q=OpenUltron+Pilot", run.call_args_list[1].args[-1])
        self.assertEqual(run.call_args_list[2].args, ("key", "Return"))

    def test_youtube_search_stays_on_youtube(self):
        with patch.object(desktop, "_ensure_chrome", return_value="Google Chrome"), \
             patch.object(desktop, "_active_window", return_value=("7", "Google Chrome")), \
             patch.object(desktop, "_screen_text", side_effect=[((1920, 1080), [{"text": "youtube.com", "x": 1, "y": 2, "box": [0, 0, 2, 2]}]), ((1920, 1080), [])]), \
             patch.object(desktop, "_run") as run, \
             patch.object(desktop.time, "sleep"):
            result = desktop.desktop_control({"action": "youtube_search", "query": "Daft Punk One More Time"})
        self.assertEqual(result["action"], "youtube_search")
        self.assertIn("youtube.com/results?search_query=Daft+Punk+One+More+Time", run.call_args_list[1].args[-1])
        self.assertNotIn("gmail", run.call_args_list[1].args[-1].casefold())

    def test_named_site_actions_use_fixed_destinations(self):
        with patch.object(desktop, "_ensure_chrome", return_value="Google Chrome"), \
             patch.object(desktop, "_active_window", return_value=("7", "Google Chrome")), \
             patch.object(desktop, "_screen_text", side_effect=[((1920, 1080), [{"text": "youtube.com", "x": 1, "y": 2, "box": [0, 0, 2, 2]}]), ((1920, 1080), []), ((1920, 1080), [{"text": "mail.google.com", "x": 1, "y": 2, "box": [0, 0, 2, 2]}]), ((1920, 1080), [])]), \
             patch.object(desktop, "_run") as run, \
             patch.object(desktop.time, "sleep"):
            desktop.desktop_control({"action": "open_youtube"})
            youtube_url = run.call_args_list[1].args[-1]
            run.reset_mock()
            desktop.desktop_control({"action": "open_gmail"})
            gmail_url = run.call_args_list[1].args[-1]
        self.assertEqual(youtube_url, "https://www.youtube.com/")
        self.assertEqual(gmail_url, "https://mail.google.com/")

    def test_navigation_reports_failure_when_address_bar_is_wrong(self):
        with patch.object(desktop, "_ensure_chrome", return_value="Google Chrome"), \
             patch.object(desktop, "_active_window", return_value=("7", "Google Chrome")), \
             patch.object(desktop, "_screen_text", return_value=((1920, 1080), [{"text": "mail.google.com", "x": 1, "y": 2, "box": [0, 0, 2, 2]}])), \
             patch.object(desktop, "_run"), patch.object(desktop.time, "sleep"):
            result = desktop.desktop_control({"action": "open_youtube"})
        self.assertFalse(result["ok"])
        self.assertEqual(result["expected_host"], "youtube.com")

    def test_open_whatsapp_uses_web_whatsapp(self):
        with patch.object(desktop, "_ensure_chrome", return_value="Google Chrome"), \
             patch.object(desktop, "_active_window", return_value=("7", "Google Chrome")), \
             patch.object(desktop, "_screen_text", side_effect=[((1920, 1080), [{"text": "web.whatsapp.com", "x": 1, "y": 2, "box": [0, 0, 2, 2]}]), ((1920, 1080), [])]), \
             patch.object(desktop, "_run"), patch.object(desktop.time, "sleep"):
            result = desktop.desktop_control({"action": "open_whatsapp"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["verified_host"], "web.whatsapp.com")

    def test_open_url_rejects_non_web_schemes_without_touching_desktop(self):
        with patch.object(desktop, "_ensure_chrome") as ensure:
            with self.assertRaises(ValueError):
                desktop.desktop_control({"action": "open_url", "url": "file:///etc/passwd"})
        ensure.assert_not_called()

    def test_ocr_coordinates_scale_to_x11_display(self):
        if importlib.util.find_spec("pytesseract") is None:
            self.skipTest("pytesseract is installed in the application image")
        class Image:
            size = (3840, 1080)
            width = 3840
            height = 1080

        data = {
            "text": ["Search"], "conf": ["95"], "block_num": [1], "par_num": [1],
            "line_num": [1], "left": [3830], "top": [100], "width": [10], "height": [20],
        }
        with patch.object(desktop.ImageGrab, "grab", return_value=Image()), \
             patch("pytesseract.image_to_data", return_value=data), \
             patch.object(desktop, "_run", return_value="1920 1080"):
            size, lines = desktop._screen_text()
        self.assertEqual(size, (1920, 1080))
        self.assertLess(lines[0]["x"], 1920)
        self.assertLess(lines[0]["y"], 1080)


if __name__ == "__main__":
    unittest.main()
