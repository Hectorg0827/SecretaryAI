"""Pure market-access evidence/renewal/catalog contracts."""
import unittest
from datetime import date
from app.intelligence.compliance.department import market_access as m

TODAY = date(2027, 1, 2)

class MarketAccessTests(unittest.TestCase):
    def test_scope(self):
        self.assertEqual(len(m.STATES), 51)
        self.assertEqual(m.scope("ny", "ma", "nonresident_vendor", "wine", "Supply licensed distributors")["destination_state"], "MA")
        for args in [("NY","NY","other","wine","activity"), ("XX","NY","other","wine","activity"),
                     ("NY","MA","made_up","wine","activity"), ("NY","MA","other","all","activity")]:
            with self.assertRaises(ValueError): m.scope(*args)

    def test_review_requires_every_item_and_evidence(self):
        keys = list(m.CHECKLIST)
        for source, items in [("http://agency.gov",keys), ("https://user@agency.gov",keys), ("https://agency.gov",keys[:-1])]:
            with self.assertRaises(ValueError): m.review(source, items, "reviewed scope with agency")
        self.assertEqual(m.review("https://agency.gov", keys, "reviewed scope with agency")["checklist"], sorted(keys))

    def test_acceptance_requires_evidence_and_actual_dates(self):
        for reference, link, issue, expiry, perpetual in [
            ("","https://agency.gov",TODAY,TODAY,False), ("R","http://agency.gov",TODAY,TODAY,False),
            ("R","https://agency.gov",date(2027,1,3),None,True), ("R","https://agency.gov",TODAY,None,False),
            ("R","https://agency.gov",TODAY,date(2027,1,1),False),
            ("R","https://agency.gov",TODAY,TODAY,True)]:
            with self.assertRaises(ValueError): m.acceptance(reference,link,issue,expiry,perpetual,TODAY)
        self.assertTrue(m.acceptance("R","https://agency.gov",TODAY,None,True,TODAY)["no_expiry_attested"])

    def test_renewal_never_implies_clearance(self):
        row = {"id":"r", "status":"accepted", "payload":{"market_access":{
            **m.scope("NY","MA","certificate_of_compliance","wine","Supply wholesalers"), "expires_on":"2027-01-03"}}}
        case = m.public_case(row,TODAY)
        self.assertEqual(case["renewal"]["level"], "due_soon")
        self.assertEqual(case["clearance"], "not_determined")
        self.assertEqual(m.public_case(row,date(2027,1,4))["renewal"]["level"],"expired")
        self.assertEqual(len(m.calendar_entries(row)),2)
        self.assertTrue(all(not item["verified_deadline"] for item in m.calendar_entries(row)))
        row["status"] = "draft"
        self.assertEqual(m.calendar_entries(row), [])

    def test_summary_preserves_unknown_clearance(self):
        case = {"status":"accepted","home_state":"NY","destination_state":"MA","category":"wine","program":"nonresident_vendor","renewal":{"level":"due_soon","days_left":3}}
        res = m.case_summary([case])
        self.assertEqual(res["renewal_attention"],1)
        self.assertEqual(res["clearance"],"not_determined")
        self.assertTrue(m.is_market_question("Our out-of-state vendor authorization"))
        self.assertTrue(m.is_market_question("Necesito un proveedor no residente"))
        self.assertFalse(m.is_market_question("How much stock?"))

    def test_catalog_does_not_guess_sku(self):
        products = [{"id":str(i), "sku":sku, "name":str(i)} for i,sku in enumerate([" A ","b","B","", "c","d"])]
        products.append({"id":"inactive","sku":"z","active":False})
        result = m.reconcile_catalog(products,[{"sku":"a"},{"sku":"c"},{"sku":"C"}])
        self.assertEqual((result["count"],result["matched"]),(6,1))
        self.assertEqual({r["item_id"]:r["status"] for r in result["products"]},
                         {"0":"matched","1":"duplicate_sku","2":"duplicate_sku","3":"missing_sku","4":"duplicate_sku","5":"missing_registry"})

if __name__ == "__main__": unittest.main()
