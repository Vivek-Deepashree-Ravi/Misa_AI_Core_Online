"""Offline tests for mapped WhatsApp sends and webhook event handling."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from misa_ai_core.agents import whatsapp


class WhatsAppAgentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.contacts = root / "contacts.json"
        self.contacts.write_text(json.dumps({"Rahul": "+919999000000"}), encoding="utf-8")
        self.db = root / "events.sqlite3"
        patches = [
            patch.object(whatsapp, "CONTACTS_PATH", self.contacts),
            patch.object(whatsapp, "DB_PATH", self.db),
            patch.object(whatsapp, "get_secret", side_effect=lambda key, default="": {
                "WHATSAPP_ACCESS_TOKEN": "test-token",
                "WHATSAPP_PHONE_NUMBER_ID": "phone-id",
                "WHATSAPP_GRAPH_API_VERSION": "v26.0",
            }.get(key, default)),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def test_contact_mapping_and_ambiguous_resolution(self):
        self.assertEqual(whatsapp._contact("rahul"), ("Rahul", "919999000000"))
        with self.assertRaises(whatsapp.WhatsAppError):
            whatsapp._contact("Unknown")

    def test_send_requires_explicit_confirmation_and_reports_acceptance(self):
        with patch.object(whatsapp, "_request") as request:
            waiting = whatsapp.send_text("Rahul", "I will be there at 10.", False)
            self.assertEqual(waiting["status"], "waiting_approval")
            request.assert_not_called()
            request.return_value = {"messages": [{"id": "wamid.1"}]}
            sent = whatsapp.send_text("Rahul", "I will be there at 10.", True)
        self.assertTrue(sent["ok"])
        self.assertEqual(sent["status"], "accepted_by_meta")
        self.assertEqual(whatsapp.delivery_status("wamid.1")["events"][0]["status"], "accepted")

    def test_webhook_event_dedup_and_incoming_body_not_stored(self):
        payload = {"entry": [{"changes": [{"value": {
            "messages": [{"id": "incoming-1", "from": "919999000000", "text": {"body": "private"}}],
            "statuses": [{"id": "wamid.1", "status": "delivered", "timestamp": "1700",
                          "recipient_id": "919999000000"}],
        }}]}]}
        whatsapp._consume_webhook(payload)
        whatsapp._consume_webhook(payload)
        incoming = whatsapp.delivery_status("incoming-1")["events"]
        self.assertEqual(len(incoming), 1)
        self.assertEqual(incoming[0]["status"], "received_not_routed")
        self.assertNotIn("private", json.dumps(incoming))
        self.assertEqual(whatsapp.delivery_status("wamid.1")["events"][0]["status"], "delivered")


if __name__ == "__main__":
    unittest.main()
