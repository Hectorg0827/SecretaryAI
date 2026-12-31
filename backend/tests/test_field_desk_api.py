from datetime import date
from unittest import IsolatedAsyncioTestCase
from unittest.mock import MagicMock, patch
from uuid import UUID

from fastapi import HTTPException
from app.api import field_sales as f


TODAY = date.today()


class Source:
    async def get_all_customers(self):
        return [dict(qb_id=k, name=k, balance=25) for k in ("mine", "private")]

    async def get_orders_last_n_days(self, days):
        return [
            dict(
                qb_id=k,
                customer_id=k,
                date=TODAY,
                total=10,
                balance=5,
                line_items=[dict(item_id="item", quantity=3, name="Pack")],
                pdf_url="secret",
            )
            for k in ("mine", "private")
        ]

    async def get_open_invoice_summaries(self):
        return [
            dict(
                qb_id="old" + k, customer_id=k, date="2020-01-01", total=20, balance=20
            )
            for k in ("mine", "private")
        ]


class FieldDeskTests(IsolatedAsyncioTestCase):
    def setUp(self):
        clock = patch.object(f, "company_today", return_value=TODAY)
        clock.start()
        self.addCleanup(clock.stop)
        self.ctx = (
            "company",
            "me",
            "sales_rep",
            {"me": "Rep", "other": "Other"},
            {"license": {"mine": {"permit": "123"}, "private": {"permit": "124"}}},
            {},
            {"me"},
            {"mine": "me", "private": "other"},
        )

    async def test_restrict_invoices_and_older_ar(self):
        with patch.object(
            f,
            "licenses",
            return_value=[
                {"licensepermitid": "123", "expirationdate": TODAY.isoformat()}
            ],
        ):
            data = await f.desk(self.ctx, Source(), None)
        self.assertEqual(len(data["accounts"]), 1)
        self.assertEqual(data["accounts"][0]["days"], 0)
        self.assertEqual(data["accounts"][0]["products"][0]["ytd"], 3)
        self.assertEqual([i["id"] for i in data["older"]], ["oldmine"])
        self.assertNotIn("private", str(data))
        self.assertNotIn("secret", str(data))

    async def test_deny_other_visits(self):
        for fn, args in [(f.save, ("private", None)), (f.visits, ("private",))]:
            with self.assertRaises(HTTPException):
                fn(*args, ctx=self.ctx, db=None)

    async def test_other_owner_badge_only(self):
        with patch.object(
            f,
            "licenses",
            return_value=[
                {"licensepermitid": "124", "description": "Restaurant", "legalname": "A", "actualaddressofpremises": "1 Main", "georeference": {"coordinates": [-74, 40]}}
            ],
        ):
            data = await f.nearby(40, -74, self.ctx, None)
        self.assertFalse(data["route"])
        self.assertIsNone(data["stops"][0]["account"])
        self.assertEqual(data["stops"][0]["assigned"], "Other")

    async def test_duplicate_license_cannot_turn_other_rep_into_prospect(self):
        base = dict(georeference={"coordinates": [-74, 40]}, description="Restaurant",
                    legalname="Sample", actualaddressofpremises="1 Main")
        rows = [
            dict(base, licensepermitid="001", description="Temporary retail"),
            dict(base, licensepermitid="124", legalname=" SAMPLE "),
            dict(base, licensepermitid="125", legalname="Wholesale", description="Wholesale Beer (Retail)"),
            dict(base, licensepermitid="126", legalname="Bar", description="Additional Bar-Seasonal"),
            dict(base, licensepermitid="127", legalname="Old", expirationdate="2000-01-01"),
            dict(base, licensepermitid="128", legalname="New", description="Liquor Store"),
            dict(base, licensepermitid="129", legalname="Importer", description="Importer"),
        ]
        with patch.object(f, "licenses", return_value=rows):
            data = await f.nearby(40, -74, self.ctx, None)
        self.assertEqual([s["permit"] for s in data["stops"]], ["124", "128"])
        self.assertEqual([s["permit"] for s in data["route"]], ["128"])
        self.assertIsNone(data["stops"][0]["account"])

    async def test_manager_sees_every_account_but_cannot_change_setup(self):
        ctx = ("company", "boss", "manager", *self.ctx[3:])
        with patch.object(f, "licenses", return_value=[]):
            data = await f.desk(ctx, Source(), None)
        self.assertEqual(len(data["accounts"]), 2)
        self.assertFalse(data["owner"])
        with self.assertRaises(HTTPException) as denied:
            f.configure(f.Settings(kind="license", ref="mine"), ctx=ctx, db=None)
        self.assertEqual(denied.exception.status_code, 403)

    async def test_only_owner_manager_and_reps_get_in(self):
        for role in ("viewer", "back_office", "warehouse", "finance_controller", None):
            with self.assertRaises(HTTPException) as denied:
                f.access({"company_id": "c", "sub": "u", "role": role}, None)
            self.assertEqual(denied.exception.status_code, 403)

    async def test_unreadable_invoice_is_an_outage_not_a_partial_list(self):
        class Broken(Source):
            async def get_orders_last_n_days(self, days):
                return [dict(qb_id="x", customer_id="mine", date="not a date", total=1)]

        with self.assertRaises(HTTPException) as failed:
            await f.desk(self.ctx, Broken(), None)
        self.assertEqual(failed.exception.status_code, 503)

    async def test_pressing_save_twice_keeps_one_visit(self):
        db = MagicMock()
        visit = f.Visit(id=UUID(int=1), notes="Low on stock", counts=[])
        self.assertEqual(f.save("mine", visit, ctx=self.ctx, db=db), {"saved": True})
        row, options = db.table.return_value.upsert.call_args
        self.assertEqual((row[0]["author"], row[0]["account"]), ("me", "mine"))
        self.assertEqual(options, {"on_conflict": "company_id,id", "ignore_duplicates": True})

    async def test_nearby_sends_a_rounded_location(self):
        with patch.object(f, "licenses", return_value=[]) as search:
            await f.nearby(40.71281, -74.00602, self.ctx, None)
        self.assertIn("within_circle(georeference,40.713,-74.006,", search.call_args.args[0])
