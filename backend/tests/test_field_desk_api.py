from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from fastapi import HTTPException
from app.api import field_sales as f


class Source:
    async def get_all_customers(self):
        return [dict(qb_id=k, name=k, balance=25) for k in ("mine", "private")]

    async def get_orders_last_n_days(self, days):
        return [
            dict(
                qb_id=k,
                customer_id=k,
                date=f.today(),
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
                {"licensepermitid": "123", "expirationdate": f.today().isoformat()}
            ],
        ):
            data = await f.desk(self.ctx, Source())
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
            data = await f.nearby(40, -74, self.ctx)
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
            data = await f.nearby(40, -74, self.ctx)
        self.assertEqual([s["permit"] for s in data["stops"]], ["124", "128"])
        self.assertEqual([s["permit"] for s in data["route"]], ["128"])
        self.assertIsNone(data["stops"][0]["account"])
