from datetime import date
from unittest import TestCase

from app.intelligence.field_sales import scope, route, history


class FieldSalesTests(TestCase):
    def test_hierarchy(self):
        team = {"a": ("s", "d"), "b": ("t", "d"), "c": ("u", "e")}
        active = set("abcdest u".replace(" ", ""))
        for actor, expected in [
            ("a", "a"),
            ("s", "sa"),
            ("d", "dab"),
            ("e", "ec"),
            ("x", ""),
        ]:
            self.assertEqual(scope(actor, "sales_rep", team, active), set(expected))
        self.assertEqual(scope("d", "sales_rep", team, active - {"s"}), set("db"))
        self.assertFalse(scope("s", "viewer", team, active))

    def test_history(self):
        def inv(day, *qty):
            return dict(
                id=day,
                invoice_date=day,
                lines=[dict(sku="x", name="X", quantity=n) for n in qty],
            )

        rows = [inv("2025-12-30", 10), inv("2026-01-10", 1, 3), inv("2026-01-01", 2)]
        item = history(rows, date(2026, 1, 12))[0]
        self.assertEqual((item["previous"], item["ytd"]), (4, 6))
        self.assertIsNone(
            history(rows + [inv("2026-01-11", None)], date(2026, 1, 12))[0]["ytd"]
        )

    def test_route(self):
        stops = [dict(point=[40, -73]), dict(point=[40, -73.99])]
        self.assertEqual(route((40, -74), stops, 1)[0]["point"], stops[1]["point"])
