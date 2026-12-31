from unittest import TestCase
from unittest.mock import MagicMock

from app.order_entry.field_dispatch import route, email_content, prepare_email, draft_id


class FieldDispatchTests(TestCase):
    def order(self):
        return {"source_ref": "field:rep:request", "requested_date": None,
                "asked": {"customer": "Store", "field_dispatch": {"mode": "email", "recipient": "orders@example.com"},
                          "lines": [{"sku": "SKU", "text": "Product", "qty": "5"}],
                          "field_stock_snapshot": [{"item_id": "item", "requested_cases": 5, "on_hand": "0", "potential_backorder": "5"}]}}

    def test_route_is_opt_in_and_validated(self):
        self.assertEqual(route({})["mode"], "queue")
        self.assertEqual(route({"field_order_route": "quickbooks"})["recipient"], "")
        for bad in ("", "orders@example.com,other@example.com", "a\nb@example.com"):
            with self.assertRaises(ValueError):
                route({"field_order_route": "email", "field_order_email": bad})
        self.assertEqual(route({"field_order_route": "email", "field_order_email": "orders@example.com"})["recipient"], "orders@example.com")

    def test_exact_full_request_in_email(self):
        content = email_content(self.order())
        self.assertIn("SKU | Product: 5 cases", content["body"])
        self.assertIn("Potential backorder for item item: 5 cases", content["body"])
        self.assertEqual(content["to"], "orders@example.com")
        self.assertNotIn("reserved stock", content["subject"])

    def test_one_pending_draft_per_company_and_request(self):
        db = MagicMock()
        db.table.return_value.upsert.return_value.execute.return_value.data = [{"id":"draft"}]
        first = prepare_email(db, "A", "rep", self.order())
        second = prepare_email(db, "A", "rep", self.order())
        self.assertEqual(first, second)
        self.assertNotEqual(first, draft_id("B", self.order()["source_ref"]))
        record, options = db.table.return_value.upsert.call_args
        self.assertEqual(record[0]["status"], "pending")
        self.assertEqual(record[0]["action_type"], "email_reply")
        self.assertTrue(options["ignore_duplicates"])
