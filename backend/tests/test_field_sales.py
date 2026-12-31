from datetime import date
from unittest import TestCase

from app.intelligence.field_sales import scope, route, history, observed_motion, replenishment_units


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


class StoreVelocityTests(TestCase):
    @staticmethod
    def visit(day, total, *, received=None, adjustment=None, previous=None, verified=False, complete=True):
        return {"id": str(day), "created_at": f"2026-12-{day:02d}T12:00:00+00:00",
                "data": {"counts": [{"sku": "A", "shelf_units": total, "backroom_units": 0,
                                    "display_units": 0 if complete else None, "received_units": received,
                                    "adjustment_units": adjustment, "previous_count_id": str(previous) if previous else None,
                                    "interval_verified": verified}]}}

    def test_real_count_with_no_order_and_verified_receipts(self):
        visits = [self.visit(1, 24), self.visit(8, 18, received=12, adjustment=0, previous=1, verified=True),
                  self.visit(15, 15, received=12, adjustment=0, previous=8, verified=True)]
        motion = observed_motion(visits)["A"]
        self.assertEqual(motion["weekly_units"], 16.5)
        self.assertEqual(motion["intervals"], 2)
        self.assertEqual(motion["latest"]["total"], 15)
        self.assertEqual(replenishment_units(16.5, 15, 0), 18)
        self.assertIsNone(replenishment_units(16.5, 15, None))

    def test_unknown_partial_and_unverified_not_zero(self):
        visits = [self.visit(1, 24), self.visit(8, 0, complete=False),
                   self.visit(15, 20, received=0, adjustment=0, previous=1, verified=True)]
        self.assertEqual(observed_motion(visits)["A"]["intervals"], 1)
        self.assertIsNone(observed_motion(visits)["A"]["weekly_units"])
        visits.append(self.visit(22, 0, received=0, adjustment=0, previous=8, verified=True))
        self.assertEqual(observed_motion(visits)["A"]["intervals"], 0)

    def test_verified_adjustment_and_zero_movement(self):
        visits = [self.visit(1, 10), self.visit(8, 8, received=0, adjustment=-2, previous=1, verified=True),
                  self.visit(15, 0, received=0, adjustment=-8, previous=8, verified=True)]
        result = observed_motion(visits)["A"]
        self.assertEqual(result["weekly_units"], 0)
        self.assertEqual(result["latest"]["total"], 0)
        self.assertIsNone(result["days_remaining"])
