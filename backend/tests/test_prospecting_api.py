from datetime import date
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException, Response

from app.api import field_sales as f

TODAY = date(2026, 12, 30)
CTX = ("company", "mine", "sales_rep", {"mine": "Me", "other": "Other"},
       {"license":{"private":{"permit":"linked"}}}, {}, {"mine"},
       {"own":"mine", "private":"other"})


def ny(permit, street, name):
    return dict(licensepermitid=permit, description="LIQUOR STORE", **{"class":"0100"}, dba=name, zipcode="11001",
                actualaddressofpremises=street, georeference={"coordinates": [-73.9, 40.7]},
                expirationdate="2027-01-01", effectivedate="2026-01-01")


class ProspectApiTest(IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", FIELD_PROSPECTING_ENABLED="true"))

    async def test_disabled_before_registry_or_customer_reads(self):
        adapter = AsyncMock()
        with patch.dict("os.environ", FIELD_PROSPECTING_ENABLED=""), patch.object(f, "licenses") as registry:
            for request in (f.nearby(40, -74, CTX, None),
                            f.prospect_list(Response(), 40, -74, 1, CTX, None, adapter),
                            f.placement_opportunities("own", Response(), CTX, None, adapter)):
                with self.assertRaises(HTTPException) as error:
                    await request
                self.assertEqual(error.exception.status_code, 404)
            registry.assert_not_called()
            adapter.get_customer_addresses.assert_not_called()

    async def test_other_rep_target_denied_before_provider_read(self):
        adapter = AsyncMock()
        with self.assertRaises(HTTPException) as denied:
            await f.placement_opportunities("private", Response(), CTX, None, adapter)
        self.assertEqual(denied.exception.status_code, 404)
        adapter.get_customer_addresses.assert_not_called()

    async def test_prospect_source_unavailable_and_no_other_rep_data(self):
        adapter = AsyncMock()
        adapter.get_all_customers.return_value = [{"qb_id":"private"}]
        adapter.get_customer_addresses.return_value = [
            dict(id="private", name="Private Account", street="2 Main St", zip="11001", state="NY")]
        response = Response()
        with patch.object(f, "company_today", return_value=TODAY), \
             patch.object(f, "_nj_snapshot", return_value=(None, "No verified NJ report")), \
             patch.object(f, "licenses", return_value=[
                 ny("linked", "3 Main St", "Private link"),
                 ny("1", "2 Main Street", "Existing location"),
                 ny("2", "4 Main St", "Prospect")]):
            result = await f.prospect_list(response, 40.7, -73.9, 2, CTX, MagicMock(), adapter)
        self.assertEqual([r["permit"] for r in result["items"]], ["2"])
        self.assertEqual(result["sources"]["NJ"]["status"], "unavailable")
        self.assertNotIn("Private Account", str(result))
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")

    async def test_missing_unindexed_customer_identity_blocks_discovery(self):
        adapter = AsyncMock()
        adapter.get_all_customers.return_value = [{"qb_id": "old"}]
        adapter.get_customer_addresses.return_value = []
        with patch.object(f, "company_today", return_value=TODAY), \
             patch.object(f, "_nj_snapshot", return_value=(None, "No verified NJ report")), \
             patch.object(f, "licenses", return_value=[ny("2", "4 Main St", "Prospect")]):
            result = await f.prospect_list(Response(), 40.7, -73.9, 2, CTX, MagicMock(), adapter)
        self.assertEqual(result["items"], [])
        self.assertIn("matching is incomplete", result["reason"])

    async def test_indexed_customer_master_alias_suppresses_duplicate(self):
        adapter = AsyncMock()
        adapter.get_all_customers.return_value = [{"qb_id": "private", "name": "Alternate Name"}]
        adapter.get_customer_addresses.return_value = [
            dict(id="private", name="Private Account", street="2 Main St", zip="11001", state="NY")]
        with patch.object(f, "company_today", return_value=TODAY), \
             patch.object(f, "_nj_snapshot", return_value=(None, "No verified NJ report")), \
             patch.object(f, "licenses", return_value=[
                 ny("1", "5 Main St", "Alternate Name"),
                 ny("2", "4 Main St", "Prospect")]):
            result = await f.prospect_list(Response(), 40.7, -73.9, 2, CTX, MagicMock(), adapter)
        self.assertEqual([r["permit"] for r in result["items"]], ["2"])
        self.assertIsNone(result["matching_warning"])
        self.assertNotIn("Alternate Name", str(result))
