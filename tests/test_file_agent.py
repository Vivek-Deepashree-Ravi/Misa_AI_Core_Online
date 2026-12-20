"""Verify approved roots, recovery copies, and safe file operations."""

import tempfile
import unittest
import importlib.util
from pathlib import Path
from unittest.mock import patch

from misa_ai_core.agents import files


class FileAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "workspace"
        self.root.mkdir()
        self.outside = Path(self.temp.name) / "outside"
        self.outside.mkdir()
        self.backups = Path(self.temp.name) / "backups"
        self.audit = Path(self.temp.name) / "audit.jsonl"
        self.roots_patch = patch.object(files, "roots", return_value=(self.root,))
        self.roots_patch.start()
        self.addCleanup(self.roots_patch.stop)
        self.backup_patch = patch.object(files, "BACKUP_DIR", self.backups)
        self.backup_patch.start()
        self.addCleanup(self.backup_patch.stop)
        self.audit_patch = patch.object(files, "AUDIT_PATH", self.audit)
        self.audit_patch.start()
        self.addCleanup(self.audit_patch.stop)

    def test_rejects_parent_traversal_and_symlink_escape(self):
        outside = self.outside / "private.txt"
        outside.write_text("private", encoding="utf-8")
        link = self.root / "shortcut"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("Symlinks are unavailable")
        for value in ("../outside/private.txt", str(link)):
            with self.subTest(path=value), self.assertRaises(ValueError):
                files._resolve(value)

    def test_blocks_credential_files_and_directories(self):
        for value in (".env", "config/google_calendar_token.json", "keys/api_keys.json"):
            with self.subTest(path=value), self.assertRaises(ValueError):
                files._resolve(value)

    def test_overwrite_requires_confirmation_and_keeps_backup(self):
        target = self.root / "report.txt"
        target.write_text("old", encoding="utf-8")
        waiting = files.file_agent({"action": "write", "path": str(target), "content": "new"})
        self.assertEqual(waiting["status"], "waiting_approval")
        self.assertEqual(target.read_text(encoding="utf-8"), "old")

        saved = files.file_agent({"action": "write", "path": str(target), "content": "new", "confirmed": True})
        self.assertTrue(saved["ok"])
        self.assertEqual(target.read_text(encoding="utf-8"), "new")
        self.assertEqual(Path(saved["backup"]).read_text(encoding="utf-8"), "old")

    def test_delete_requires_confirmation_and_is_recoverable(self):
        target = self.root / "draft.txt"
        target.write_text("keep me", encoding="utf-8")
        waiting = files.file_agent({"action": "delete", "path": str(target)})
        self.assertEqual(waiting["status"], "waiting_approval")
        self.assertTrue(target.exists())

        removed = files.file_agent({"action": "delete", "path": str(target), "confirmed": True})
        self.assertTrue(removed["ok"])
        self.assertFalse(target.exists())
        restored = files.file_agent({"action": "restore", "path": str(target),
                                     "backup_name": Path(removed["recovery_copy"]).name})
        self.assertTrue(restored["ok"])
        self.assertEqual(target.read_text(encoding="utf-8"), "keep me")

    def test_search_returns_matches_without_reading_other_roots(self):
        (self.root / "notes.txt").write_text("robotics project", encoding="utf-8")
        (self.outside / "secret.txt").write_text("robotics", encoding="utf-8")
        result = files.file_agent({"action": "search", "path": str(self.root), "query": "robotics"})
        self.assertTrue(result["ok"])
        self.assertEqual([item["path"] for item in result["matches"]], [str(self.root / "notes.txt")])

    def test_creates_excel_and_word_documents(self):
        if importlib.util.find_spec("openpyxl") is None or importlib.util.find_spec("docx") is None:
            self.skipTest("openpyxl and python-docx are installed in the application image")
        spreadsheet = self.root / "report.xlsx"
        word_file = self.root / "summary.docx"
        created_sheet = files.file_agent({"action": "create_excel", "path": str(spreadsheet),
                                          "rows": [["Name", "Status"], ["Misa", "Ready"]]})
        created_doc = files.file_agent({"action": "create_docx", "path": str(word_file),
                                        "title": "Summary", "content": "First line\nSecond line"})
        self.assertTrue(created_sheet["ok"])
        self.assertTrue(created_doc["ok"])
        from openpyxl import load_workbook
        from docx import Document

        self.assertEqual(load_workbook(spreadsheet, data_only=True).active["A2"].value, "Misa")
        self.assertIn("First line", [paragraph.text for paragraph in Document(word_file).paragraphs])


if __name__ == "__main__":
    unittest.main()
