"""Unverified seed rules for the shared rulebook catalog.

Built deterministically from ``state_matrix.py`` (never checked by a person,
so every seed is ``unverified``) plus placeholders with NO value
(``needs_source``) for facts we do not know for certain: federal excise
rates, filing deadlines, hemp/THC rules, trade-practice limits, export rules.

The SQL migration 20261221090100_compliance_rulebook_seed.sql is generated
from ``render_seed_sql()``; a test keeps the two in sync.

The source_url on a seed is only WHERE A PERSON SHOULD START CHECKING. It is
not evidence that the value is right.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from ..state_matrix import STATE_MATRIX
from .rulebook import default_recheck_days

TTB_HOME = "https://www.ttb.gov"
FDA_HOME = "https://www.fda.gov"
SEED_NOTE = ("Seed copied from the legacy state matrix. Never checked by a person. "
             "Confirm on the official source before use.")
NEEDS_SOURCE_NOTE = "No confirmed value. A person must find it on the official source."
DEPARTMENT_STATES = ("NY", "NJ", "FL")


def _seed(*, rule_key: str, rule_kind: str, jurisdiction_code: str, title: str,
          product_category: str = "all", direction: str = "any",
          value_decimal: Optional[Decimal] = None, value_unit: Optional[str] = None,
          value_text: Optional[str] = None, source_url: str, notes: str) -> dict:
    has_value = value_decimal is not None or bool(value_text)
    return {
        "rule_key": rule_key,
        "rule_kind": rule_kind,
        "jurisdiction_code": jurisdiction_code,
        "product_category": product_category,
        "direction": direction,
        "title": title,
        "value_decimal": None if value_decimal is None else str(value_decimal),
        "value_unit": value_unit,
        "value_text": value_text,
        "source_url": source_url,
        "status": "unverified" if has_value else "needs_source",
        "recheck_interval_days": default_recheck_days(product_category),
        "notes": SEED_NOTE if has_value else NEEDS_SOURCE_NOTE,
    }


def build_jurisdictions() -> list[dict]:
    rows = [{"code": "US", "level": "country", "parent_code": None, "name": "United States"}]
    for code, rules in sorted(STATE_MATRIX.items()):
        rows.append({"code": f"US-{code}", "level": "state", "parent_code": "US",
                     "name": rules.state_name})
    return rows


def build_seed_rules() -> list[dict]:
    seeds: list[dict] = []
    # Federal (country level): values unknown to us -> needs_source.
    for category, unit in (("wine", "USD_per_wine_gallon"),
                           ("spirits", "USD_per_proof_gallon"),
                           ("beer", "USD_per_barrel")):
        seeds.append(_seed(
            rule_key="excise_rate", rule_kind="excise_rate", jurisdiction_code="US",
            product_category=category, value_unit=unit, source_url=TTB_HOME,
            title=f"Federal excise tax rate - {category}",
            notes=NEEDS_SOURCE_NOTE + " Rate classes, credits and reduced rates must be "
                  "entered as separate verified rules (use abv_min_exclusive/abv_max_inclusive).",
        ))
    seeds.append(_seed(rule_key="excise_return.due_rule", rule_kind="filing_deadline",
                       jurisdiction_code="US", title="Federal excise tax return due date",
                       source_url=TTB_HOME, notes=NEEDS_SOURCE_NOTE))
    seeds.append(_seed(rule_key="operations_report.due_rule", rule_kind="filing_deadline",
                       jurisdiction_code="US", title="Federal operations report due date",
                       source_url=TTB_HOME, notes=NEEDS_SOURCE_NOTE))
    for key, title, url in (
        ("import.federal_importer_permit", "Federal importer permit requirement", TTB_HOME),
        ("import.label_approval", "Label approval (COLA) requirement for imports", TTB_HOME),
        ("import.fda_facility_registration", "FDA food facility registration", FDA_HOME),
        ("import.fda_prior_notice", "FDA prior notice of imported food", FDA_HOME),
    ):
        seeds.append(_seed(rule_key=key, rule_kind="import_requirement", jurisdiction_code="US",
                           direction="import", title=title, source_url=url,
                           notes=NEEDS_SOURCE_NOTE))
    seeds.append(_seed(rule_key="export.certificate_requirements", rule_kind="export_requirement",
                       jurisdiction_code="US", direction="export",
                       title="Export certificates and destination-country requirements",
                       source_url=TTB_HOME, notes=NEEDS_SOURCE_NOTE))
    for key, title in (("trade_practice.gift", "Gifts or free goods to retailers"),
                       ("trade_practice.discount", "Discounts and quantity pricing"),
                       ("trade_practice.promotion", "Promotions, samples and advertising support")):
        seeds.append(_seed(rule_key=key, rule_kind="trade_practice", jurisdiction_code="US",
                           title=f"Federal trade practice - {title}", source_url=TTB_HOME,
                           notes=NEEDS_SOURCE_NOTE))
    seeds.append(_seed(rule_key="product_eligibility.hemp_thc", rule_kind="product_eligibility",
                       jurisdiction_code="US", product_category="hemp_thc",
                       title="Hemp-derived THC (Delta-9) beverage eligibility",
                       source_url=FDA_HOME, notes=NEEDS_SOURCE_NOTE))

    for code, rules in sorted(STATE_MATRIX.items()):
        jcode = f"US-{code}"
        url = rules.regulator_url
        for category in ("wine", "spirits", "beer"):
            rate = getattr(rules.excise_tax, f"{category}_per_gallon")
            seeds.append(_seed(
                rule_key="excise_rate", rule_kind="excise_rate", jurisdiction_code=jcode,
                product_category=category, value_unit="USD_per_wine_gallon",
                value_decimal=rate if rate > 0 else None, source_url=url,
                title=f"{rules.state_name} excise tax rate - {category}",
                notes="",
            ))
        seeds.append(_seed(
            rule_key="brand_registration.required", rule_kind="brand_registration",
            jurisdiction_code=jcode, source_url=url,
            value_text="yes" if rules.brand_registration_required else "no",
            title=f"{rules.state_name} brand registration required", notes=""))
        if rules.brand_registration_required:
            for category in ("wine", "spirits", "beer"):
                fee = Decimal(str(getattr(rules, f"brand_reg_fee_{category}")))
                seeds.append(_seed(
                    rule_key="brand_registration.fee", rule_kind="registration_fee",
                    jurisdiction_code=jcode, product_category=category, value_unit="USD",
                    value_decimal=fee if fee > 0 else None, source_url=url,
                    title=f"{rules.state_name} brand registration fee - {category}", notes=""))
        seeds.append(_seed(
            rule_key="excise_report.frequency", rule_kind="reporting_frequency",
            jurisdiction_code=jcode, value_text=rules.reporting_frequency, source_url=url,
            title=f"{rules.state_name} excise/activity report frequency", notes=""))
        if code in DEPARTMENT_STATES:
            seeds.append(_seed(rule_key="excise_return.due_rule", rule_kind="filing_deadline",
                               jurisdiction_code=jcode, source_url=url,
                               title=f"{rules.state_name} excise return due date", notes=""))
            seeds.append(_seed(rule_key="product_eligibility.hemp_thc",
                               rule_kind="product_eligibility", jurisdiction_code=jcode,
                               product_category="hemp_thc", source_url=url,
                               title=f"{rules.state_name} hemp-derived THC beverage rules",
                               notes=""))
            for key, title in (("trade_practice.gift", "gifts to retailers"),
                               ("trade_practice.discount", "discounts"),
                               ("trade_practice.promotion", "promotions")):
                seeds.append(_seed(rule_key=key, rule_kind="trade_practice",
                                   jurisdiction_code=jcode, source_url=url,
                                   title=f"{rules.state_name} trade practice - {title}",
                                   notes=""))
    return seeds


def _sql_literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def render_seed_sql() -> str:
    lines = [
        "-- GENERATED by app.intelligence.compliance.department.seeds.render_seed_sql().",
        "-- UNVERIFIED seeds only: no row here was checked by a person. needs_source",
        "-- rows deliberately carry NO value. Do not edit by hand.",
        "",
        "INSERT INTO public.compliance_jurisdictions (code, level, parent_code, name) VALUES",
    ]
    jrows = build_jurisdictions()
    lines.append(",\n".join(
        f"({_sql_literal(j['code'])}, {_sql_literal(j['level'])}, "
        f"{_sql_literal(j['parent_code'])}, {_sql_literal(j['name'])})" for j in jrows
    ) + "\nON CONFLICT (code) DO NOTHING;")
    lines.append("")
    cols = ("rule_key", "rule_kind", "jurisdiction_code", "product_category", "direction",
            "title", "value_decimal", "value_unit", "value_text", "source_url", "status",
            "recheck_interval_days", "notes")
    lines.append("INSERT INTO public.compliance_rulebook_rules (" + ", ".join(cols) + ") VALUES")
    rendered = []
    for seed in build_seed_rules():
        values = []
        for col in cols:
            if col == "value_decimal" and seed[col] is not None:
                values.append(seed[col])
            else:
                values.append(_sql_literal(seed[col]))
        rendered.append("(" + ", ".join(values) + ")")
    lines.append(",\n".join(rendered))
    lines.append("ON CONFLICT (rule_key, jurisdiction_code, product_category, direction, version)\n"
                 "    WHERE company_id IS NULL DO NOTHING;")
    lines.append("")
    return "\n".join(lines)
