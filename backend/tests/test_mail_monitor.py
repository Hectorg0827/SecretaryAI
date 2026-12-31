"""Offline provider contract tests. Never use real mail or credentials."""
import base64
import io
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, AsyncMock

from app.communications.mail_scan import _gmail, _outlook, _text, MAX_FILE, read_window
from app.communications.triage import normalize_provider_message

NOW = datetime(2026, 12, 28, tzinfo=timezone.utc)


def encode(data):
    return base64.urlsafe_b64encode(data).decode()


class MailScanTests(unittest.IsolatedAsyncioTestCase):
    def test_attachment_limits(self):
        self.assertEqual(_text("x.csv", encode(b"a,b\x00")), "a,b")
        self.assertEqual(_text("x.xlsx", encode(b"invalid")), "")
        self.assertEqual(_text("x.exe", encode(b"ignored")), "")
        self.assertEqual(_text("x.txt", encode(b"a" * (MAX_FILE + 1))), "")

    def test_workbook_formula_not_evaluated(self):
        import openpyxl
        book = openpyxl.Workbook()
        book.active.append(["supplier", "amount", "formula"])
        book.active.append(["Acme", 12, "=6+2"])
        output = io.BytesIO()
        book.save(output)
        result = _text("report.xlsx", encode(output.getvalue()))
        self.assertIn("Acme | 12", result)
        self.assertNotIn("6+2", result)

    def test_gmail_window(self):
        client = Mock()
        api = client._get_service().users().messages()
        api.list.return_value.execute.return_value = {"messages": [{"id": "a"}]}
        api.get.return_value.execute.return_value = {
            "id": "a", "threadId": "t", "internalDate": "1798416000000",
            "payload": {"headers": [{"name": "From", "value": "x@example.org"},
                                    {"name": "To", "value": "y@example.org"}],
                        "parts": [{"filename": "a.csv", "body": {"size": 3, "data": encode(b"a,b")}}]}}
        client._extract_body.return_value = "Please send pricing"
        row, = _gmail(client, True, NOW)
        self.assertEqual(row["direction"], "sent")
        self.assertEqual(row["extracted_text"], "a,b")
        self.assertEqual(normalize_provider_message("gmail", row).thread_id, "t")
        self.assertEqual(api.list.call_args.kwargs["labelIds"], ["SENT"])
        self.assertTrue(api.list.call_args.kwargs["q"].startswith("after:"))
        api.send.assert_not_called()

    async def test_graph_sends_only_to_fixed_origin(self):
        client = Mock(get=AsyncMock())
        client.get.return_value = Mock()
        client.get.return_value.json.return_value = {
            "value": [{"id": "m", "receivedDateTime": NOW.isoformat()}],
            "@odata.nextLink": "https://example.org/steal"}
        with self.assertRaises(ValueError):
            await _outlook(client, False, NOW)
        self.assertEqual(client.get.await_count, 1)

    async def test_graph_sent_recipient(self):
        client = Mock(get=AsyncMock())
        client.get.return_value = Mock()
        client.get.return_value.json.return_value = {"value": [{
            "id": "m", "sentDateTime": NOW.isoformat(), "conversationId": "thread",
            "toRecipients": [{"emailAddress": {"address": "a@example.org"}}]}]}
        row, = await _outlook(client, True, NOW)
        self.assertEqual((row["direction"], row["to"]), ("sent", "a@example.org"))
        self.assertIn("sentitems", client.get.call_args.args[0])

    async def test_no_connected_account(self):
        with self.assertRaises(ValueError):
            await read_window(Mock(email_provider=lambda: None), NOW)
