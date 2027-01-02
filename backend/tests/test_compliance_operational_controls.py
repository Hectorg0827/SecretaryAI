"""Focused operational contract tests; no external filing, accounting or real shipments."""
from datetime import date, datetime, timezone
from unittest.mock import patch
from app.intelligence.compliance.department import market_access, operational_controls as controls, rulebook

NOW = datetime(2027, 1, 2, tzinfo=timezone.utc)
TODAY = NOW.date()

def test_quarantine_is_normalized_and_lot_specific():
    rows = [{"sku":" A ", "lot_code":" L1 ", "status":"open"},
            {"sku":"B","lot_code":"L2","status":"closed"}]
    assert controls.recall_hit(rows,"a")
    assert controls.recall_hit(rows,"A","l1")
    assert not controls.recall_hit(rows,"A","L2")
    assert not controls.recall_hit(rows,"B")

def test_unavailable_evidence_cannot_clear_eligibility():
    result = controls.eligibility(None, "tenant", "acct", "NY",
               [{"sku":"X","qty":"2"}], TODAY, lambda *_: None)
    assert result["verdict"] == "unknown"
    assert result["lines"][0]["checks"]["recall"] == "unknown"

def test_active_recall_overrides_unknown():
    with patch.object(controls, "open_recalls", return_value=[{"sku":"X","lot_code":"L","status":"open"}]):
        result = controls.eligibility(None, "tenant", "acct", "NY",
                   [{"sku":"X","qty":"2"}], TODAY, lambda *_: None)
    assert result["verdict"] == "problem"

def test_filing_routes_are_category_and_program_specific():
    assert market_access.filing_route("MA","certificate_of_compliance","spirits")["mode"] == "guided_online"
    assert market_access.filing_route("NC","nonresident_vendor","beer")["mode"] == "guided_form"
    assert market_access.filing_route("NC","nonresident_vendor","spirits")["mode"] == "research_required"
    assert market_access.filing_route("NJ","other","wine")["mode"] == "research_required"

def test_coverage_does_not_use_federal_or_other_state_rules_for_state():
    r = rulebook.Rule(id="1", rule_key="brand_registration.required", rule_kind="registration",
                      jurisdiction_code="US", status="verified", checked_by="person",
                      source_url="https://www.ttb.gov/", last_checked_at=NOW)
    result = controls.coverage([r], "tenant", "NY", "beer", NOW)
    assert all(x["status"] == "missing" for x in result["topics"])

def test_attention_is_deterministic_and_detects_expired_case():
    packet = {"id":"1","status":"accepted","payload":{"market_access":{
        "destination_state":"MA","expires_on":"2027-01-01"}}}
    with patch.object(controls,"read_all",return_value=[packet]), patch.object(controls,"open_recalls",return_value=[]), \
         patch.object(controls.confirmed,"read_own_rules",return_value=[]):
        one = controls.attention(None,"tenant",TODAY)
        assert one == controls.attention(None,"tenant",TODAY)
    assert one[0]["urgent"] and one[0]["kind"] == "market_renewal"
