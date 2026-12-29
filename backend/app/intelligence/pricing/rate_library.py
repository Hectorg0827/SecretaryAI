"""Starting list of duty, tariff, customs-fee and excise rates for FOB pricing.

These are SUGGESTIONS read from official sources on ``AS_OF``. None is used in
a price until a person at the company confirms it against its official link;
confirming writes a verified row to ``compliance_rulebook_rules``. The monthly
review then watches the same link for changes.

Not included on purpose: reduced CBMA rates (they need an assignment from the
foreign producer), and duty lines not checked here (cider, vermouth, low-value
rum). A missing rate is reported as missing, never guessed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

AS_OF = date(2026, 12, 24)

TTB = "https://www.ttb.gov/taxes/tax-audit/tax-and-fee-rates"
HTS = "https://hts.usitc.gov/reststop/search?keyword="
USTR_301 = ("https://ustr.gov/sites/default/files/files/Press/Releases/2026/"
            "FLIP%20301%20Investigation%20Final%20Action%20FRN%207-23-26%20FINAL.pdf")
MPF_NOTICE = ("https://www.federalregister.gov/documents/2026/07/31/2026-15530/"
              "customs-user-fees-to-be-adjusted-for-inflation-in-fiscal-year-2027")
HMF_RULE = "https://www.ecfr.gov/current/title-19/chapter-I/part-24/section-24.24"
NY = "https://www.tax.ny.gov/bus/bev/abt.htm"
NJ = "https://www.nj.gov/treasury/taxation/excisetaxrate.shtml"
FL_WINE = "https://www.flsenate.gov/Laws/Statutes/2026/564.06"
FL_LIQUOR = "https://www.flsenate.gov/Laws/Statutes/2026/565.12"
FL_BEER = "https://m.flsenate.gov/Statutes/563.05"

# Wine, beer and spirits map to the rulebook's product categories.
TAX_CLASS_CATEGORY = {
    "still_wine": "wine", "sparkling_wine": "wine", "carbonated_wine": "wine", "cider": "wine",
    "beer": "beer", "spirits": "spirits", "non_alcoholic": "non_alcoholic",
}
EU = frozenset("AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split())
COUNTRY_NAMES = {
    "AR": "Argentina", "AU": "Australia", "BR": "Brazil", "CA": "Canada", "CL": "Chile", "CO": "Colombia",
    "CR": "Costa Rica", "DO": "Dominican Republic", "EC": "Ecuador", "GT": "Guatemala", "GY": "Guyana",
    "HN": "Honduras", "IL": "Israel", "JP": "Japan", "KR": "South Korea", "MX": "Mexico", "NI": "Nicaragua",
    "NZ": "New Zealand", "PE": "Peru", "SV": "El Salvador", "TT": "Trinidad and Tobago",
    "GB": "United Kingdom", "UY": "Uruguay", "VE": "Venezuela", "ZA": "South Africa", "CH": "Switzerland",
    "US": "United States",
}


@dataclass(frozen=True)
class SuggestedRate:
    rule_key: str
    title: str
    value: str
    unit: str
    source_url: str
    jurisdiction: str = "US"
    category: str = "all"
    kind: str = "import_requirement"
    json: dict = field(default_factory=dict)
    effective_from: Optional[str] = None
    note: str = ""

    @property
    def key(self) -> str:
        band = f"{self.json.get('abv_min_exclusive', '')}-{self.json.get('abv_max_inclusive', '')}"
        return f"{self.rule_key}|{self.jurisdiction}|{self.category}|{band}"


def _band(low: Optional[str], high: Optional[str]) -> dict:
    out = {}
    if low is not None:
        out["abv_min_exclusive"] = low
    if high is not None:
        out["abv_max_inclusive"] = high
    return out


def _excise(j: str, cat: str, title: str, value: str, unit: str, url: str, low=None, high=None,
            suffix: str = "", note: str = "") -> SuggestedRate:
    return SuggestedRate("excise_rate" + suffix, title, value, unit, url, j, cat, "excise_rate",
                         _band(low, high), note=note)


def _tariff(code: str, name: str, pct: str, method: str = "add") -> SuggestedRate:
    how = (f"Tops the normal duty up to {pct}% in total" if method == "floor" else f"Added on top of the normal duty")
    return SuggestedRate(f"tariff.additional.{code.lower()}", f"Section 301 tariff on goods from {name}", pct,
                         "percent_of_value", USTR_301, json={"method": method}, effective_from="2026-07-24",
                         note=f"{how}. Some product lines are exempt; your customs broker can confirm yours.")


_FLAT_10 = {"AR": "Argentina", "EC": "Ecuador", "SV": "El Salvador", "GT": "Guatemala", "HN": "Honduras",
            "TT": "Trinidad and Tobago", "GB": "the United Kingdom", "MX": "Mexico", "CA": "Canada"}
_FLAT_12_5 = {"AU": "Australia", "BR": "Brazil", "CL": "Chile", "CO": "Colombia", "CR": "Costa Rica",
              "DO": "the Dominican Republic", "GY": "Guyana", "IL": "Israel", "NZ": "New Zealand",
              "NI": "Nicaragua", "PE": "Peru", "ZA": "South Africa", "UY": "Uruguay", "VE": "Venezuela"}

SUGGESTED: tuple[SuggestedRate, ...] = (
    # Normal customs duty (HTS chapter 22, bottles of 2 liters or less)
    SuggestedRate("duty.still_wine", "Customs duty: still wine up to 14% alcohol", "0.063", "USD_per_liter",
                  HTS + "2204.21.50", category="wine", json={**_band(None, "14"), "hts": "2204.21.50"}),
    SuggestedRate("duty.still_wine", "Customs duty: still wine over 14% alcohol", "0.169", "USD_per_liter",
                  HTS + "2204.21.80", category="wine", json={**_band("14", None), "hts": "2204.21.80"},
                  note="Read from a secondary source, not the official page. Check this one with extra care."),
    SuggestedRate("duty.sparkling_wine", "Customs duty: sparkling wine", "0.198", "USD_per_liter",
                  HTS + "2204.10.00", category="wine", json={"hts": "2204.10.00"}),
    SuggestedRate("duty.beer", "Customs duty: beer made from malt", "0", "USD_per_liter",
                  HTS + "2203.00.00", category="beer", json={"hts": "2203.00.00"}),
    SuggestedRate("duty.spirits", "Customs duty: bottled spirits", "0", "USD_per_liter",
                  HTS + "2208.40.40", category="spirits", json={"hts": "2208.40.40"},
                  note="Free for the usual rum, whisky, gin, vodka, tequila, brandy and liqueur lines. "
                       "Rum valued at $3 or less per proof liter pays duty. The monthly review watches the main rum line. "
                       "Read from a secondary source, not the official page. Check this one with extra care."),
    # Extra tariffs by country of origin
    *(_tariff(c, n, "10") for c, n in _FLAT_10.items()),
    *(_tariff(c, n, "12.5") for c, n in _FLAT_12_5.items()),
    _tariff("eu", "the European Union", "10", "floor"),
    _tariff("jp", "Japan", "12.5", "floor"),
    _tariff("kr", "South Korea", "12.5", "floor"),
    _tariff("ch", "Switzerland", "12.5", "floor"),
    # Customs fees
    SuggestedRate("fee.mpf", "Customs merchandise processing fee", "0.3464", "percent_of_value", MPF_NOTICE,
                  json={"min_per_entry": "34.58", "max_per_entry": "670.86"}, effective_from="2026-10-01",
                  note="Changes every October 1."),
    SuggestedRate("fee.hmf", "Harbor maintenance fee (ocean freight)", "0.125", "percent_of_value", HMF_RULE),
    # Federal excise tax, general rates
    _excise("US", "wine", "Federal excise tax: still wine up to 16% alcohol", "1.07", "USD_per_wine_gallon", TTB, None, "16"),
    _excise("US", "wine", "Federal excise tax: still wine over 16% to 21%", "1.57", "USD_per_wine_gallon", TTB, "16", "21"),
    _excise("US", "wine", "Federal excise tax: still wine over 21% to 24%", "3.15", "USD_per_wine_gallon", TTB, "21", "24"),
    _excise("US", "wine", "Federal excise tax: sparkling wine", "3.40", "USD_per_wine_gallon", TTB, suffix=".sparkling_wine"),
    _excise("US", "wine", "Federal excise tax: carbonated wine", "3.30", "USD_per_wine_gallon", TTB, suffix=".carbonated_wine"),
    _excise("US", "wine", "Federal excise tax: hard cider under 8.5%", "0.226", "USD_per_wine_gallon", TTB, suffix=".cider"),
    _excise("US", "spirits", "Federal excise tax: distilled spirits", "13.50", "USD_per_proof_gallon", TTB,
            note="General rate. An importer with a CBMA assignment from the producer can pay less."),
    _excise("US", "beer", "Federal excise tax: beer", "18.00", "USD_per_barrel", TTB,
            note="General rate. An importer with a CBMA assignment from the brewer can pay less."),
    # New York
    _excise("US-NY", "wine", "New York excise tax: wine up to 24%", "0.30", "USD_per_wine_gallon", NY, None, "24"),
    _excise("US-NY", "beer", "New York excise tax: beer", "0.14", "USD_per_wine_gallon", NY,
            note="New York City adds its own tax on beer and on liquor over 24%."),
    _excise("US-NY", "spirits", "New York excise tax: liquor over 24%", "1.70", "USD_per_liter", NY, "24", None,
            note="New York City adds its own tax on beer and on liquor over 24%."),
    _excise("US-NY", "spirits", "New York excise tax: liquor over 2% to 24%", "0.67", "USD_per_liter", NY, "2", "24"),
    _excise("US-NY", "wine", "New York excise tax: cider", "0.0379", "USD_per_wine_gallon", NY, suffix=".cider"),
    # Added on top of the state tax for sales delivered in New York City (used by the tax report).
    _excise("US-NY", "spirits", "New York City extra tax: liquor over 24%", "0.264", "USD_per_liter", NY, "24", None, suffix="_nyc"),
    _excise("US-NY", "beer", "New York City extra tax: beer", "0.12", "USD_per_wine_gallon", NY, suffix="_nyc"),
    # New Jersey
    _excise("US-NJ", "wine", "New Jersey excise tax: apple cider, 3.2% to 7%", "0.15", "USD_per_wine_gallon", NJ, "3.199", "7", suffix=".cider"),
    _excise("US-NJ", "wine", "New Jersey excise tax: wine", "0.875", "USD_per_wine_gallon", NJ),
    _excise("US-NJ", "beer", "New Jersey excise tax: beer", "0.12", "USD_per_wine_gallon", NJ),
    _excise("US-NJ", "spirits", "New Jersey excise tax: liquor", "5.50", "USD_per_wine_gallon", NJ),
    # Florida
    _excise("US-FL", "wine", "Florida excise tax: wine under 17.259%", "2.25", "USD_per_wine_gallon", FL_WINE, None, "17.258"),
    _excise("US-FL", "wine", "Florida excise tax: wine 17.259% and over", "3.00", "USD_per_wine_gallon", FL_WINE, "17.258", None),
    _excise("US-FL", "wine", "Florida excise tax: natural sparkling wine", "3.50", "USD_per_wine_gallon", FL_WINE, suffix=".sparkling_wine"),
    _excise("US-FL", "wine", "Florida excise tax: cider up to 7%", "0.89", "USD_per_wine_gallon", FL_WINE, None, "7", suffix=".cider"),
    _excise("US-FL", "beer", "Florida excise tax: beer", "0.48", "USD_per_wine_gallon", FL_BEER),
    _excise("US-FL", "spirits", "Florida excise tax: liquor 17.259% to 55.78%", "6.50", "USD_per_wine_gallon", FL_LIQUOR, "17.258", "55.78"),
    _excise("US-FL", "spirits", "Florida excise tax: liquor over 55.78%", "9.53", "USD_per_wine_gallon", FL_LIQUOR, "55.78", None),
)
BY_KEY = {rate.key: rate for rate in SUGGESTED}
assert len(BY_KEY) == len(SUGGESTED)


def tariff_code(country: str) -> str:
    return "eu" if country in EU else country.lower()


def country_label(country: Optional[str]) -> str:
    if not country:
        return ""
    return "European Union" if country in EU and country not in COUNTRY_NAMES else COUNTRY_NAMES.get(country, country)
