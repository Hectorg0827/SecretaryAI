"""Compliance department pure logic: rulebook, excise math, workflows."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.intelligence.compliance.department import excise, rulebook, seeds, workflows
from app.intelligence.compliance.department.rulebook import Rule

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
TENANT = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
PERSON = "33333333-3333-3333-3333-333333333333"


def verified(**kw) -> Rule:
    base = dict(id="r-v", rule_key="excise_rate", rule_kind="excise_rate",
                jurisdiction_code="US-NY", product_category="wine", company_id=TENANT,
                value_decimal=Decimal("0.30"), value_unit="USD_per_wine_gallon",
                source_url="https://example.gov/rates", last_checked_at=NOW - timedelta(days=1),
                checked_by=PERSON, status="verified", title="NY wine rate")
    base.update(kw)
    return Rule(**base)


def seed(**kw) -> Rule:
    base = dict(id="r-s", rule_key="excise_rate", rule_kind="excise_rate",
                jurisdiction_code="US-NY", product_category="wine",
                value_decimal=Decimal("0.99"), value_unit="USD_per_wine_gallon",
                source_url="https://example.gov", status="unverified", title="NY seed")
    base.update(kw)
    return Rule(**base)


# ─── Excise math, hand-checked ──────────────────────────────────────────────

def test_wine_gallons_case_of_twelve_750ml():
    # 12 x 750 ml = 9000 ml; 9000 / 3785.411784 = 2.37755... gal
    wg = excise.wine_gallons(Decimal("750"), Decimal("12"))
    assert excise.q_gal(wg) == "2.3775"


def test_proof_gallons_formula_80_proof():
    # 2.3775 wg at 40% ABV: proof 80 -> x 0.80 = 1.9020 pg
    wg = excise.wine_gallons(Decimal("750"), Decimal("12"))
    assert excise.q_gal(excise.proof_gallons(wg, Decimal("40"))) == "1.9020"


def test_one_point_seven_five_litre_six_pack_and_one_litre():
    # 6 x 1750 ml = 10.5 L -> 2.7738 gal ; 1 L -> 0.2642 gal
    assert excise.q_gal(excise.wine_gallons(excise.container_ml("1.75L"), Decimal(6))) == "2.7738"
    assert excise.q_gal(excise.wine_gallons(excise.container_ml("1L"), Decimal(1))) == "0.2642"


def test_exactly_one_gallon_and_barrel():
    wg = excise.wine_gallons(Decimal("3785.411784"), Decimal(1))
    assert wg == Decimal(1)
    assert excise.barrels(Decimal(62)) == Decimal(2)


def test_twelve_ounce_can_case():
    # 24 x 12 fl oz = 288 fl oz = 2.25 gal exactly (128 fl oz per gallon)
    wg = excise.wine_gallons(excise.container_ml("12oz"), Decimal(24))
    assert wg == Decimal("2.25")


def test_cases_and_units_combine_and_floats_rejected():
    assert excise.total_units(cases="2", units_per_case="12", units="3") == Decimal(27)
    with pytest.raises(excise.ExciseError):
        excise.total_units(cases="2")
    with pytest.raises(Exception):
        excise.calculate_line({"container_ml": "750ml", "units": 1.5, "abv_pct": "12"})
    with pytest.raises(excise.ExciseError):
        excise.proof_gallons(Decimal(1), Decimal(101))


# ─── Rulebook ───────────────────────────────────────────────────────────────

def test_jurisdiction_chain_most_local_first():
    assert rulebook.jurisdiction_chain("US-NY-CI-NYC") == ["US-NY-CI-NYC", "US-NY", "US"]
    parents = {"US-NY-CI-NYC": "US-NY-CO-KINGS"}
    assert rulebook.jurisdiction_chain("US-NY-CI-NYC", parents) == [
        "US-NY-CI-NYC", "US-NY-CO-KINGS", "US-NY", "US"]
    with pytest.raises(rulebook.RulebookError):
        rulebook.jurisdiction_chain("US-NY-XX-Z")


def test_seed_is_never_usable_and_lola_says_confirm():
    res = rulebook.resolve([seed()], rule_key="excise_rate", jurisdiction_code="US-NY",
                           product_category="wine", company_id=TENANT, now=NOW)
    assert res.usable is False and res.reason == "unverified"
    text = rulebook.lola_statement(res, now=NOW)
    links = [tok.strip("()[]<>.,;:") for tok in text.split() if tok.strip("()[]<>").startswith("https://")]
    assert "UNVERIFIED" in text and "confirm" in text
    assert links == ["https://example.gov"]  # exactly the official link, shown once


def test_verified_company_rule_beats_seed_and_is_usable():
    res = rulebook.resolve([seed(), verified()], rule_key="excise_rate",
                           jurisdiction_code="US-NY", product_category="wine",
                           company_id=TENANT, now=NOW)
    assert res.usable and res.rule.id == "r-v"
    assert "verified" in rulebook.lola_statement(res, now=NOW)


def test_other_tenant_rule_is_invisible():
    res = rulebook.resolve([seed(), verified(company_id=OTHER)], rule_key="excise_rate",
                           jurisdiction_code="US-NY", product_category="wine",
                           company_id=TENANT, now=NOW)
    assert res.rule.id == "r-s" and not res.usable


def test_stale_verification_needs_recheck():
    old = verified(last_checked_at=NOW - timedelta(days=400))
    res = rulebook.resolve([old], rule_key="excise_rate", jurisdiction_code="US-NY",
                           product_category="wine", company_id=TENANT, now=NOW)
    assert not res.usable and res.reason == "verified_stale"


def test_hemp_rules_have_short_recheck_interval():
    assert rulebook.default_recheck_days("hemp_thc") == 30
    clean = rulebook.validate_proposal({
        "rule_kind": "product_eligibility", "rule_key": "product_eligibility.hemp_thc",
        "jurisdiction_code": "us-ny", "product_category": "hemp_thc", "title": "Hemp rule",
        "recheck_interval_days": 365})
    assert clean["recheck_interval_days"] == 30 and clean["jurisdiction_code"] == "US-NY"


def test_most_local_unverified_rule_blocks_fallback_to_verified_state():
    city = seed(id="r-city", jurisdiction_code="US-NY-CI-NYC")
    res = rulebook.resolve([verified(), city], rule_key="excise_rate",
                           jurisdiction_code="US-NY-CI-NYC", product_category="wine",
                           company_id=TENANT, now=NOW)
    assert res.rule.id == "r-city" and not res.usable


def test_most_local_verified_rule_wins():
    city = verified(id="r-city", jurisdiction_code="US-NY-CI-NYC", value_decimal=Decimal("1"))
    res = rulebook.resolve([verified(), city], rule_key="excise_rate",
                           jurisdiction_code="US-NY-CI-NYC", product_category="wine",
                           company_id=TENANT, now=NOW)
    assert res.usable and res.rule.id == "r-city"


def test_two_live_verified_versions_are_ambiguous():
    res = rulebook.resolve([verified(), verified(id="r-v2", version=2)], rule_key="excise_rate",
                           jurisdiction_code="US-NY", product_category="wine",
                           company_id=TENANT, now=NOW)
    assert not res.usable and res.reason.startswith("ambiguous")


def test_build_verified_version_requires_link_and_value():
    with pytest.raises(rulebook.RulebookError):
        rulebook.build_verified_version(seed(), verifier_id=PERSON, source_url="http://x.gov",
                                        now=NOW, company_id=TENANT)
    empty = seed(value_decimal=None, status="needs_source")
    with pytest.raises(rulebook.RulebookError):
        rulebook.build_verified_version(empty, verifier_id=PERSON,
                                        source_url="https://x.gov/r", now=NOW, company_id=TENANT)
    row = rulebook.build_verified_version(empty, verifier_id=PERSON, source_url="https://x.gov/r",
                                          now=NOW, company_id=TENANT,
                                          overrides={"value_decimal": "0.30"})
    assert row["status"] == "verified" and row["supersedes_id"] == "r-s"
    assert row["value_decimal"] == "0.30" and row["checked_by"] == PERSON
    with pytest.raises(rulebook.RulebookError):
        rulebook.build_verified_version(seed(company_id=OTHER), verifier_id=PERSON,
                                        source_url="https://x.gov/r", now=NOW, company_id=TENANT)


# ─── Seeds ──────────────────────────────────────────────────────────────────

def test_seeds_are_unverified_and_needs_source_has_no_value():
    rows = seeds.build_seed_rules()
    assert rows and all(r["status"] in ("unverified", "needs_source") for r in rows)
    for r in rows:
        assert r["source_url"].startswith("https://")
        if r["status"] == "needs_source":
            assert r["value_decimal"] is None and not r["value_text"]
    federal = [r for r in rows if r["jurisdiction_code"] == "US" and r["rule_kind"] == "excise_rate"]
    assert federal and all(r["status"] == "needs_source" for r in federal)
    ny_wine = next(r for r in rows if r["jurisdiction_code"] == "US-NY"
                   and r["rule_key"] == "excise_rate" and r["product_category"] == "wine")
    assert ny_wine["status"] == "unverified" and Decimal(ny_wine["value_decimal"]) > 0
    hemp = [r for r in rows if r["product_category"] == "hemp_thc"]
    assert hemp and all(r["recheck_interval_days"] == 30 for r in hemp)


def test_seed_migration_matches_generator():
    path = (Path(__file__).resolve().parents[1] / "supabase" / "migrations"
            / "20261221090100_compliance_rulebook_seed.sql")
    assert path.read_text(encoding="utf-8") == seeds.render_seed_sql()


# ─── Excise drafts ──────────────────────────────────────────────────────────

def _resolver(rules):
    def resolve(**kw):
        return rulebook.resolve(rules, company_id=TENANT, now=NOW, **kw)
    return resolve


def _req(lines, scope="state", state="NY"):
    return excise.DraftRequest(scope=scope, state_code=state, period_start=date(2026, 11, 1),
                               period_end=date(2026, 11, 30), lines=lines, source_label="test")


LINE = {"sku": "W1", "product_category": "wine", "container_ml": "750ml", "cases": "10",
        "units_per_case": "12", "abv_pct": "13.5"}


def test_state_draft_uses_only_verified_rate():
    draft = excise.build_excise_draft(_req([LINE]), _resolver([verified()]), now=NOW)
    assert draft["blockers"] == [] and draft["can_mark_ready_for_review"]
    # 120 x 750 = 90 L = 23.7755 gal x 0.30 = 7.13
    assert draft["lines"][0]["wine_gallons"] == "23.7755"
    assert draft["lines"][0]["tax_due"] == "7.13"
    assert draft["grand_total_tax_due"] == "7.13"
    assert draft["rules_used"][0]["source_url"] == "https://example.gov/rates"


def test_unverified_rate_blocks_draft_and_tax_is_not_guessed():
    draft = excise.build_excise_draft(_req([LINE]), _resolver([seed()]), now=NOW)
    assert not draft["can_mark_ready_for_review"]
    assert draft["grand_total_tax_due"] is None
    assert draft["lines"][0]["tax_due"] is None
    assert draft["blockers"][0]["reason"] == "rate_not_verified"


def test_federal_spirits_proof_gallon_rate_and_abv_class():
    rate = verified(id="f1", jurisdiction_code="US", product_category="spirits",
                    value_decimal=Decimal("10.00"), value_unit="USD_per_proof_gallon")
    line = {"product_category": "spirits", "container_ml": "750ml", "units": "12", "abv_pct": "40"}
    draft = excise.build_excise_draft(_req([line], scope="federal", state=None),
                                      _resolver([rate]), now=NOW)
    # 1.902 pg x 10 = 19.02
    assert draft["lines"][0]["tax_due"] == "19.02"
    low = verified(id="w-low", jurisdiction_code="US", value_json={"abv_max_inclusive": "16"})
    high = verified(id="w-high", jurisdiction_code="US", value_json={"abv_min_exclusive": "16"},
                    value_decimal=Decimal("2"))
    wine = dict(LINE, abv_pct="18")
    draft = excise.build_excise_draft(_req([wine], scope="federal", state=None),
                                      _resolver([low, high]), now=NOW)
    assert draft["lines"][0]["rate_rule_id"] == "w-high"


def test_unsupported_state_and_csv_injection_safe():
    with pytest.raises(excise.ExciseError):
        excise.build_excise_draft(_req([LINE], state="CA"), _resolver([]), now=NOW)
    bad = dict(LINE, sku="=HYPERLINK(1)")
    draft = excise.build_excise_draft(_req([bad]), _resolver([verified()]), now=NOW)
    csv_text = excise.draft_to_csv(draft)
    assert "'=HYPERLINK" in csv_text and "GRAND_TOTAL_TAX_DUE,7.13" in csv_text


# ─── Workflows ──────────────────────────────────────────────────────────────

def test_status_machines_block_skipping_review():
    with pytest.raises(workflows.WorkflowError):
        workflows.check_transition(workflows.PACKET_TRANSITIONS, "draft", "submitted_externally")
    workflows.check_transition(workflows.PACKET_TRANSITIONS, "ready_for_review", "signed_off")
    with pytest.raises(workflows.WorkflowError):
        workflows.check_transition(workflows.EXCISE_DRAFT_TRANSITIONS, "draft", "filed_externally")


def test_journey_reminder_and_checklist():
    today = date(2026, 12, 21)
    item = {"id": "j", "title": "NY license", "item_type": "state_wholesaler_license",
            "status": "approved", "expires_on": "2027-02-01"}
    assert workflows.journey_reminder(item, today)["level"] == "renew_now"
    assert workflows.journey_reminder(dict(item, expires_on="2026-12-01"), today)["level"] == "expired"
    assert workflows.journey_reminder(dict(item, expires_on="2028-01-01"), today) is None
    cl = workflows.checklist_for("label_checklist")
    assert cl["items"] and "Confirm" in cl["notice"]


def test_trade_practice_unverified_needs_review_verified_limit_applies():
    unverified = seed(id="t", rule_key="trade_practice.gift", product_category="all",
                      value_decimal=None)
    out = workflows.check_trade_practice(kind="gift", value_usd="25", jurisdictions=["US-NY"],
                                         product_category="wine",
                                         resolver=_resolver([unverified]))
    assert out["overall"] == "needs_person_review"
    limit = verified(id="t2", rule_key="trade_practice.gift", product_category="all",
                     value_decimal=None, value_json={"max_value_usd": "10"})
    out = workflows.check_trade_practice(kind="gift", value_usd="25", jurisdictions=["US-NY"],
                                         product_category="wine", resolver=_resolver([limit]))
    assert out["overall"] == "blocked_by_verified_rule"
    out = workflows.check_trade_practice(kind="gift", value_usd="5", jurisdictions=["US-NY"],
                                         product_category="wine", resolver=_resolver([limit]))
    assert out["overall"] == "within_verified_limits"


def test_recall_without_traceability_does_not_invent_customers():
    out = workflows.recall_affected(workflows.NoLotTraceability(), TENANT, "SKU", "LOT1")
    assert out["traceability_connected"] is False and out["shipments"] == []


def test_calendar_only_dates_verified_deadlines():
    today = date(2026, 12, 21)
    deadline = verified(id="d", rule_key="excise_return.due_rule", rule_kind="filing_deadline",
                        value_decimal=None, value_json={"day_of_following_month": 31},
                        title="NY excise return")
    unver = rulebook.resolve([seed(id="d2", rule_key="excise_return.due_rule", value_decimal=None,
                                   status="needs_source")],
                             rule_key="excise_return.due_rule", jurisdiction_code="US-NY",
                             company_id=TENANT, now=NOW)
    ver = rulebook.resolve([deadline], rule_key="excise_return.due_rule",
                           jurisdiction_code="US-NY", product_category="wine",
                           company_id=TENANT, now=NOW)
    cal = workflows.build_calendar(
        today=today, days=60,
        journey_items=[{"id": "j", "title": "Permit", "item_type": "ttb_importer_permit",
                        "status": "approved", "expires_on": "2027-01-15"}],
        packets=[], drafts=[{"id": "x", "status": "draft", "jurisdiction_code": "US-NY"}],
        manual=[{"id": "m", "title": "Call lawyer", "due_on": "2026-12-30"}],
        deadline_resolutions=[ver, unver])
    titles = [e["title"] for e in cal["entries"]]
    assert "NY excise return" in titles
    due = next(e for e in cal["entries"] if e["title"] == "NY excise return")
    assert due["date"] == "2026-12-31" and due["verified_deadline"]
    assert any("deadline not verified" in n["title"] for n in cal["needs_confirmation"])
    assert "Expires: Permit" in titles and "Call lawyer" in titles


def test_effective_dates_apply_when_no_date_is_given():
    # Review finding: a verified rule outside its effective period must not be
    # usable "today" just because the caller passed no explicit date.
    future = verified(effective_from=date(2027, 6, 1))
    ended = verified(id="r-old", effective_to=date(2026, 1, 31))
    assert not rulebook.is_usable_as_fact(future, now=NOW)
    assert not rulebook.is_usable_as_fact(ended, now=NOW)
    assert rulebook.is_usable_as_fact(future, now=NOW, on_date=date(2027, 7, 1))
    res = rulebook.resolve([future], rule_key="excise_rate", jurisdiction_code="US-NY",
                           product_category="wine", company_id=TENANT, now=NOW)
    assert not res.usable
    assert rulebook.is_usable_as_fact(verified(effective_from=date(2026, 1, 1)), now=NOW)


def test_calendar_repeats_verified_monthly_deadline_through_horizon():
    deadline = verified(id="d", rule_key="excise_return.due_rule", rule_kind="filing_deadline",
                        value_decimal=None, value_json={"day_of_following_month": 15},
                        product_category="all", title="Monthly return")
    res = rulebook.resolve([deadline], rule_key="excise_return.due_rule",
                           jurisdiction_code="US-NY", company_id=TENANT, now=NOW)
    cal = workflows.build_calendar(today=date(2026, 12, 22), days=120, journey_items=[],
                                   packets=[], drafts=[], manual=[], deadline_resolutions=[res])
    dates = [e["date"] for e in cal["entries"] if e["title"] == "Monthly return"]
    assert cal["horizon"] == "2027-04-21"
    assert dates == ["2027-01-15", "2027-02-15", "2027-03-15", "2027-04-15"]
