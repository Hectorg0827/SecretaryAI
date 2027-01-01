from datetime import date, timedelta
import unittest
from app.intelligence.prospecting import candidates, opportunities, ny_site

TODAY = date(2026, 12, 30)


def site(permit, name, street, point, state="NY"):
    return dict(permit=permit, name=name, street=street, zip="11001", state=state,
                point=point, category="Package retail")


def inv(account, sku, n=0, status="paid", observed=True, qty=1):
    return dict(id=account+sku+str(n), customer_id=account, date=TODAY-timedelta(days=n),
                status=status, line_items_observed=observed,
                line_items=[dict(item_id=sku, quantity=qty)])


class ProspectingTest(unittest.TestCase):
    def test_nearby_companywide_dedup_and_order(self):
        sites = [
            site("a", "Not my customer", "10 Main Street", [40.7, -73.9]),
            site("b", "Permit already linked", "20 Main St", [40.7, -73.9]),
            site("c", "Other name", "10 Main St Suite 4", [40.7, -73.9]),
            site("d", "Far", "40 Main", [41.7, -73.9]),
            site("e", "New Store", "50 Main", [40.701, -73.9]),
            site("f", "Further Store", "60 Main", [40.709, -73.9]),
            site("g", "Same location", "50 Main", [40.702, -73.9]),
            site("h", "Second license at linked address", "20 Main Street", [40.701, -73.9]),
        ]
        result = candidates(sites, [dict(name="Not my customer", street="10 Main St", state="NY", zip="11001")],
                            {"b"}, 40.7, -73.9, 2)
        self.assertEqual([r["permit"] for r in result], ["e", "f"])
        self.assertNotIn("point", result[0])

    def test_ny_requires_active_retail_and_geocode(self):
        row = dict(licensepermitid="123", description="LIQUOR STORE", **{"class":"0100"}, dba="A", zipcode="11001",
                   actualaddressofpremises="10 Main", georeference={"coordinates": [-73.9, 40.7]},
                   expirationdate="2027-01-01", effectivedate="2026-01-01")
        self.assertIsNotNone(ny_site(row, TODAY))
        grocery = {**row, "description": "Grocery Store", "class": "0071"}
        other = {**grocery, "class": "0081"}
        self.assertNotEqual(ny_site(grocery, TODAY)["license_type"], ny_site(other, TODAY)["license_type"])
        for code in ("", "0100", "9999"):
            self.assertIsNone(ny_site({**grocery, "class": code}, TODAY))
        self.assertIsNone(ny_site(None, TODAY))
        for patch in [{"expirationdate":"2026-01-01"},{"effectivedate":"2027-01-01"},
                      {"description":"WHOLESALE LIQUOR"},{"georeference":None},
                      {"georeference":"invalid"},{"georeference":[1,2]},{"expirationdate":None}]:
            self.assertIsNone(ny_site({**row, **patch}, TODAY))

    def test_opportunity_uses_active_catalog_multiple_reps_and_missing_target(self):
        peers = {"a":"R1","b":"R1","c":"R2","d":"R2","e":"R3"}
        rows = [inv("mine", "old")] + [inv(p, "old") for p in peers]
        rows += [inv(p,"new") for p in ("a","b","c")]
        rows += [inv(p,"inactive") for p in ("a","b","c")]
        catalog = [{"id":"new","name":"New Product","sku":"123"},
                   {"id":"inactive","name":"Inactive","active":False},{"id":"old","name":"Old"}]
        result = opportunities("mine", peers, rows, catalog, TODAY)
        self.assertEqual([i["item_id"] for i in result["items"]], ["new"])
        self.assertNotIn("accounts", result["items"][0])
        self.assertNotIn("representatives", result["items"][0])
        self.assertFalse(opportunities("mine", peers, rows+[inv("mine","new",20)],catalog,TODAY)["items"])
        self.assertFalse(opportunities("mine", peers, rows+[inv("mine","unknown",2,observed=False)],catalog,TODAY)["items"])
        self.assertFalse(opportunities("mine", {"a":"R1","b":"R1","c":"R1","d":"R1","e":"R1"}, rows,catalog,TODAY)["items"])
        self.assertFalse(opportunities("mine", peers, rows+[inv("c","unknown",2,observed=False)],catalog,TODAY)["items"])

    def test_no_placement_signal_from_zero_or_return_only_target(self):
        peers = {"a": "R1", "b": "R1", "c": "R2", "d": "R2", "e": "R3"}
        rows = [inv(p, "new") for p in peers]
        for qty in (0, -1):
            with self.subTest(qty=qty):
                result = opportunities("mine", peers, rows + [inv("mine", "old", qty=qty)],
                                       [{"id": "new", "name": "New"}], TODAY)
                self.assertFalse(result["items"])

    def test_void_and_paid_versions_of_one_invoice_are_ambiguous_in_either_order(self):
        peers = {"a": "R1", "b": "R1", "c": "R2", "d": "R2", "e": "R3"}
        rows = [inv("mine", "old")] + [inv(p, "new") for p in peers]
        catalog = [{"id": "new", "name": "New"}]
        self.assertTrue(opportunities("mine", peers, rows, catalog, TODAY)["items"])
        for paid in rows[:2]:
            void = {**paid, "status": "void", "line_items": []}
            for order in (rows + [void], [void] + rows):
                with self.subTest(account=paid["customer_id"], first=order[0]["status"]):
                    self.assertFalse(opportunities("mine", peers, order, catalog, TODAY)["items"])

    def test_voided_and_old_peers_do_not_qualify(self):
        peers = {"a":"R1","b":"R1","c":"R2","d":"R2","e":"R3"}
        rows = [inv("mine","old")] + [inv(p,"old") for p in peers]
        rows += [inv("a","new"), inv("b","new",status="void"), inv("c","new",100)]
        self.assertFalse(opportunities("mine", peers, rows,[{"id":"new","name":"New"}],TODAY)["items"])


if __name__ == "__main__":
    unittest.main()
