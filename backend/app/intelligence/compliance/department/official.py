"""Rules read from official sources, waiting for a person to confirm them.

Like the pricing rate library, these are SUGGESTIONS read on ``READ_ON``. None
is treated as fact until an owner or manager opens the official link and
confirms it; confirming writes a verified row for that company only. Excise
rates are not repeated here: they come from ``pricing.rate_library`` so the
Pricing Desk and Compliance can never disagree about a tax rate.

Text is a plain-language summary, not the wording of the law.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

READ_ON = date(2026, 12, 29)

NY_LABELS = "https://www.nysenate.gov/legislation/laws/ABC/107-A"
NY_LABEL_PAGE = "https://sla.ny.gov/brand-label-registration"
NY_RETURN = "https://www.tax.ny.gov/pdf/current_forms/abt/mt40i.pdf"
NY_PRICES = "https://www.nysenate.gov/legislation/laws/ABC/101-B"
NY_TRADE = "https://sla.ny.gov/trade-practice-issues"
NY_HEMP = "https://content.govdelivery.com/accounts/NYOCM/bulletins/43370e0"
NJ_RETURN = "https://www.nj.gov/treasury/taxation/pdf/other_forms/alcohol/r1a.pdf"
NJ_BRANDS = "https://regulations.justia.com/states/new-jersey/title-13/chapter-2/subchapter-33/section-13-2-33-2"
NJ_TRADE = "https://regulations.justia.com/states/new-jersey/title-13/chapter-2/subchapter-24/section-13-2-24-1"
NJ_DISPLAY = "https://regulations.justia.com/states/new-jersey/title-13/chapter-2/subchapter-24/section-13-2-24-2"
NJ_HEMP = "https://www.nj.gov/treasury/taxation/hempbev.shtml"
FL_RETURN = "https://www.flsenate.gov/Laws/Statutes/2024/561.50"
FL_BEER = "https://flsenate.gov/Laws/Statutes/2026/Chapter563/All"
FL_WINE = "https://flsenate.gov/Laws/Statutes/2025/Chapter564/All"
FL_LIQUOR = "https://flsenate.gov/Laws/Statutes/2024/Chapter565/All"
FL_TRADE = "https://m.flsenate.gov/Statutes/561.42"
TTB_IMPORT = "https://www.ttb.gov/import-export/itd/importing-bottled-alcohol-beverages-into-the-united-states"
TTB_REPORTS = "https://www.ttb.gov/taxes/tax-audit/due-dates-for-operational-reports"
TTB_EXPORT = "https://www.ttb.gov/import-export/itd/ttb-distilled-spirits-exporters-of-taxpaid-distilled-spirits"
TTB_UNDER_7 = "https://www.ttb.gov/regulated-commodities/beverage-alcohol/wine/7percentorless"
TIED_HOUSE = "https://www.ecfr.gov/current/title-27/chapter-I/subchapter-A/part-6/subpart-C"
TIED_HOUSE_OK = "https://www.ecfr.gov/current/title-27/chapter-I/subchapter-A/part-6/subpart-D"
FDA_RENEWAL = "https://www.fda.gov/food/hfp-constituent-updates/fda-reminds-food-facilities-biennial-renewal-requirements"
FDA_PRIOR_NOTICE = "https://www.law.cornell.edu/cfr/text/21/1.279"
FDA_FSVP = "https://www.fda.gov/food/food-safety-modernization-act-fsma/final-rule-foreign-supplier-verification-programs-fsvp-glance"
FDA_FSVP_ALCOHOL = "https://www.law.cornell.edu/cfr/text/21/1.501"
FDA_ALLERGENS = "https://www.fda.gov/food/food-labeling-nutrition/food-allergies"
FDA_NUTRITION = ("https://www.fda.gov/food/labeling-nutrition-guidance-documents-regulatory-information/"
                 "small-business-nutrition-labeling-exemption")
FDA_DETENTION = "https://www.fda.gov/industry/fda-import-process/detention-hearing"
FDA_REPORTABLE = "https://www.fda.gov/Food/ComplianceEnforcement/RFR/default.htm"
ORGANIC_LABELS = "https://www.law.cornell.edu/cfr/text/7/205.301"
ORGANIC_EXEMPT = "https://www.law.cornell.edu/cfr/text/7/205.101"
ORGANIC_IMPORT = "https://www.ams.usda.gov/NOPInternationalAgreements"
ORGANIC_SOE = "https://www.ams.usda.gov/sites/default/files/media/SOE-FR-Fact-Sheet.pdf"
ORGANIC_ALCOHOL = "https://www.ams.usda.gov/grades-standards/organic-alcohol"
ORGANIC_WINE = "https://www.ams.usda.gov/sites/default/files/media/Labeling%20Organic%20Wine.pdf"


@dataclass(frozen=True)
class OfficialRule:
    rule_key: str
    kind: str
    jurisdiction: str
    title: str
    source_url: str
    text: Optional[str] = None
    value: Optional[str] = None
    unit: Optional[str] = None
    category: str = "all"
    json: dict = field(default_factory=dict)
    note: str = ""
    topic: str = "alcohol"  # alcohol | fda | organic | hemp

    @property
    def key(self) -> str:
        return f"{self.rule_key}|{self.jurisdiction}|{self.category}"


def _due(jurisdiction: str, state: str, day: int, url: str, *, months: int = 1, text: str) -> tuple[OfficialRule, OfficialRule]:
    every = "monthly" if months == 1 else "every two months"
    return (
        OfficialRule("excise_return.due_rule", "filing_deadline", jurisdiction, f"{state} excise return due date", url,
                     text=text, json={"day_of_following_month": day, "period_months": months}),
        OfficialRule("excise_report.frequency", "reporting_frequency", jurisdiction,
                     f"{state} excise/activity report frequency", url, text=every, json={"period_months": months}),
    )


def _fee(jurisdiction: str, state: str, category: str, value: str, url: str, note: str) -> OfficialRule:
    return OfficialRule("brand_registration.fee", "registration_fee", jurisdiction,
                        f"{state} brand registration fee - {category}", url, value=value, unit="USD",
                        category=category, note=note)


_NJ_FEE = "One fee for each original filing, whatever the product. Changing a filing costs $10."
_NY_FEE = "Yearly amount in the law. Registrations run for three years, and small batches are exempt from the fee."

OFFICIAL: tuple[OfficialRule, ...] = (
    # ── New York ──
    *_due("US-NY", "New York", 20, NY_RETURN,
          text="Due by the 20th of the following month, even when no tax is due. Liquor is reported in liters and wine in gallons."),
    OfficialRule("brand_registration.required", "brand_registration", "US-NY", "New York brand registration - wine", NY_LABEL_PAGE,
                 text="Wine over 7% alcohol needs no registration, but keep the appointment letter and the federal label approval. "
                      "Wine of 7% or less must be registered.",
                 category="wine", json={"required": False, "applies_over_abv": "7"}),
    OfficialRule("brand_registration.required", "brand_registration", "US-NY", "New York brand registration - spirits", NY_LABEL_PAGE,
                 text="Required for all liquor sold in New York.", category="spirits", json={"required": True}),
    OfficialRule("brand_registration.required", "brand_registration", "US-NY", "New York brand registration - beer", NY_LABEL_PAGE,
                 text="Required for all beer sold in New York.", category="beer", json={"required": True}),
    _fee("US-NY", "New York", "spirits", "250", NY_LABELS, _NY_FEE),
    _fee("US-NY", "New York", "beer", "150", NY_LABELS, _NY_FEE),
    _fee("US-NY", "New York", "wine", "50", NY_LABELS,
         "Only for wine that must be registered. Wine with a federal label approval pays no state fee."),
    OfficialRule("price_posting.due_rule", "price_posting", "US-NY", "New York price schedules (liquor and wine)", NY_PRICES,
                 text="Prices to retailers are filed by the 5th and start the first day of the next month. "
                      "Prices to wholesalers are filed by the 25th and start the first day of the second month after."),
    OfficialRule("trade_practice.discount", "trade_practice", "US-NY", "New York trade practice - discounts", NY_PRICES,
                 text="Every retailer must be offered the same price and quantity discount. Only two discounts are allowed: "
                      "quantity discounts on liquor or wine, and up to 1% for payment within 10 days. No rebates or free goods."),
    OfficialRule("trade_practice.gift", "trade_practice", "US-NY", "New York trade practice - gifts to retailers", NY_TRADE,
                 text="Giving a retailer anything of value to win a sale is not allowed. Branded items for the store are allowed "
                      "up to a yearly cap. Branded items for consumers have no cap."),
    OfficialRule("trade_practice.promotion", "trade_practice", "US-NY", "New York trade practice - promotions", NY_TRADE,
                 text="Mail-in rebates are allowed when the retailer takes no part. Rebates used on the spot in the store are not. "
                      "Ads may name several retailers if they are not the main point of the ad."),
    OfficialRule("product_eligibility.hemp_thc", "product_eligibility", "US-NY", "New York hemp-derived THC beverage rules", NY_HEMP,
                 text="State rule: no more than 1 mg of THC per container. The federal limit since December 11, 2026 is lower: 0.4 mg.",
                 category="hemp_thc", topic="hemp"),
    # ── New Jersey ──
    *_due("US-NJ", "New Jersey", 15, NJ_RETURN, months=2,
          text="Filed every two months (January-February, March-April and so on). Due by the 15th of the month after the period, "
               "even with no sales."),
    OfficialRule("brand_registration.required", "brand_registration", "US-NJ", "New Jersey brand registration required", NJ_BRANDS,
                 text="A brand registration schedule is filed for every product.", json={"required": True}),
    *(_fee("US-NJ", "New Jersey", c, "23", NJ_BRANDS, _NJ_FEE) for c in ("beer", "spirits", "wine")),
    OfficialRule("trade_practice.discount", "trade_practice", "US-NJ", "New Jersey trade practice - discounts", NJ_TRADE,
                 text="Competing retailers must get the same prices, credit and discounts. A retail incentive (RIP) rebate is limited to "
                      "$1,000, to 50 cases of wine or spirits or 250 cases of beer, needs a matching offer for five cases or fewer, "
                      "and is paid by check."),
    OfficialRule("trade_practice.gift", "trade_practice", "US-NJ", "New Jersey trade practice - gifts to retailers", NJ_TRADE,
                 text="Services, allowances or anything of value given to one retailer must be open to competitors on the same terms."),
    OfficialRule("trade_practice.promotion", "trade_practice", "US-NJ", "New Jersey trade practice - promotions", NJ_DISPLAY,
                 text="A promotional item in a display worth $300 or less must go to a consumer. One worth more than $300 stays the "
                      "supplier's property."),
    OfficialRule("product_eligibility.hemp_thc", "product_eligibility", "US-NJ", "New Jersey hemp-derived THC beverage rules", NJ_HEMP,
                 text="Alcohol wholesalers and retailers had to stop selling intoxicating hemp drinks on November 14, 2026. Anything over "
                      "0.4 mg of THC per container is cannabis and is sold only by licensed cannabis retailers.",
                 category="hemp_thc", json={"allowed_for_alcohol_wholesalers": False}, topic="hemp",
                 note="Sales from April 13 to December 11, 2026 owed a $3.75 per gallon tax. That return is due January 15, 2027."),
    # ── Florida ──
    *_due("US-FL", "Florida", 10, FL_RETURN,
          text="Report and tax are due by the 10th of each month for the previous month's sales."),
    OfficialRule("brand_registration.required", "brand_registration", "US-FL", "Florida brand registration required", FL_LIQUOR,
                 text="Each brand that needs a federal label approval is licensed every year.", json={"required": True}),
    _fee("US-FL", "Florida", "beer", "30", FL_BEER, "Every year, for each brand or label."),
    _fee("US-FL", "Florida", "spirits", "30", FL_LIQUOR, "Every year, for each brand. Paid by the primary American source of supply."),
    _fee("US-FL", "Florida", "wine", "15", FL_WINE, "Every year, for each brand. Paid by the primary American source of supply."),
    OfficialRule("trade_practice.discount", "trade_practice", "US-FL", "Florida trade practice - discounts", FL_TRADE,
                 text="Normal trade discounts are allowed on wine and liquor. Rebates to retailers are not. Credit runs until the 10th day "
                      "after the week of the sale."),
    OfficialRule("trade_practice.gift", "trade_practice", "US-FL", "Florida trade practice - gifts to retailers", FL_TRADE,
                 text="Gifts, loans and rebates to retailers are not allowed. Branded items for the bar are sold at no less than cost. "
                      "A distributor may give up to 10 cases of glassware a year to each location."),
    OfficialRule("trade_practice.promotion", "trade_practice", "US-FL", "Florida trade practice - promotions", FL_TRADE,
                 text="Durable advertising items may be rented, loaned or sold with no dollar limit. Consumer items such as T-shirts and "
                      "openers are sold at no less than cost."),
    # ── Federal: alcohol ──
    OfficialRule("excise_return.due_rule", "filing_deadline", "US", "Federal excise tax return due date", TTB_IMPORT,
                 text="Importers of bottled alcohol pay federal excise tax to U.S. Customs when the goods enter, not on a monthly TTB "
                      "return. Producers and bonded premises file TTB returns.", json={"paid_at_import": True}),
    OfficialRule("operations_report.due_rule", "filing_deadline", "US", "Federal operations report due date", TTB_REPORTS,
                 text="TTB lists operations reports for wineries, breweries and distilled spirits plants, most due the 15th of the month "
                      "after the period. It lists none for alcohol importers or wholesalers.", json={"applies_to_importers": False}),
    OfficialRule("import.federal_importer_permit", "import_requirement", "US", "Federal importer permit requirement", TTB_IMPORT,
                 text="Required before importing wine, spirits or malt beverages (form TTB F 5100.24). No fee. The importer must keep a "
                      "staffed U.S. office, or use an importer who already has a permit."),
    OfficialRule("import.label_approval", "import_requirement", "US", "Label approval (COLA) requirement for imports", TTB_IMPORT,
                 text="Each different label needs a COLA (form TTB F 5100.31) in hand when the goods arrive. Some products need approval "
                      "of the formula or lab results first."),
    OfficialRule("export.certificate_requirements", "export_requirement", "US", "Export certificates and destination-country requirements",
                 TTB_EXPORT, text="Export rules are in 27 CFR part 28. Tax already paid on spirits can be claimed back with form TTB F 5110.30 "
                                  "and proof of export. Some countries ask for a Certificate of Free Sale or a VI-1 form.",
                 note="Read for spirits. Check the wine or beer page for those products."),
    OfficialRule("trade_practice.gift", "trade_practice", "US", "Federal trade practice - Gifts or free goods to retailers", TIED_HOUSE,
                 text="Giving retailers equipment, supplies, money, services or free goods to win business away from competitors is not "
                      "allowed, unless one of the listed exceptions applies."),
    OfficialRule("trade_practice.promotion", "trade_practice", "US", "Federal trade practice - Promotions, samples and advertising support",
                 TIED_HOUSE_OK, text="Product displays: up to $300 per brand at one time in one store. Samples: only for a store that has not "
                                     "bought the brand in 12 months, up to 3 liters of wine or spirits or 3 gallons of beer. Consumer tastings "
                                     "in stores are allowed. You may not pay a retailer for display space."),
    OfficialRule("trade_practice.discount", "trade_practice", "US", "Federal trade practice - Discounts and quantity pricing", TIED_HOUSE,
                 text="Credit to a retailer may not run past 30 days from delivery. Forcing a quota, or tying one product to another, is "
                      "not allowed. State discount rules usually decide the rest."),
    # ── Federal: hemp ──
    OfficialRule("product_eligibility.hemp_thc", "product_eligibility", "US", "Hemp-derived THC (Delta-9) beverage eligibility", NY_HEMP,
                 text="Since December 11, 2026 a finished hemp product may hold no more than 0.4 mg of total THC per container. "
                      "Above that, federal law treats it as marijuana.",
                 category="hemp_thc", json={"max_total_thc_mg_per_container": "0.4"}, topic="hemp",
                 note="Read from New York State's notice about the federal change (Public Law 119-37, section 781)."),
    # ── FDA ──
    OfficialRule("import.fda_facility_registration", "import_requirement", "US", "FDA food facility registration", FDA_RENEWAL,
                 text="Every place that makes, packs or holds food or drinks for the U.S., here or abroad, registers with FDA. "
                      "Registration is renewed between October 1 and December 31 of every even year, with a DUNS number. "
                      "A registration that is not renewed expires.",
                 json={"renewal": "even_years_oct_1_to_dec_31"}, topic="fda"),
    OfficialRule("import.fda_prior_notice", "import_requirement", "US", "FDA prior notice of imported food", FDA_PRIOR_NOTICE,
                 text="FDA must be told before each shipment arrives, alcohol included: at least 2 hours before by road, 4 hours by air or "
                      "rail, and 8 hours by water. Not more than 15 days ahead on FDA's website, or 30 days through Customs' system.",
                 json={"hours_road": 2, "hours_air_rail": 4, "hours_water": 8}, topic="fda"),
    OfficialRule("fda.fsvp", "import_requirement", "US", "FDA foreign supplier verification (FSVP) for food and non-alcoholic drinks", FDA_FSVP,
                 text="The U.S. importer keeps a written program for each food and each foreign supplier: a qualified person, a hazard "
                      "analysis, supplier checks, and a new review at least every three years. The importer's DUNS number goes on "
                      "every entry. This covers products such as coffee, juice drinks and mixers.",
                 json={"review_years": 3}, topic="fda"),
    OfficialRule("fda.fsvp_alcohol_exemption", "import_requirement", "US", "FDA foreign supplier verification - alcohol is exempt", FDA_FSVP_ALCOHOL,
                 text="Alcoholic beverages are exempt when the foreign producer is registered with FDA and makes a product that would need "
                      "a federal alcohol permit here.", topic="fda"),
    OfficialRule("fda.label_under_7_wine", "label_requirement", "US", "Wine under 7% alcohol follows FDA food labels", TTB_UNDER_7,
                 text="Wine under 7% needs no federal label approval (COLA). It needs an FDA food label instead: ingredients, nutrition "
                      "facts and allergens. The government health warning is still required from 0.5% alcohol.",
                 category="wine", json={"under_abv": "7"}, topic="fda"),
    OfficialRule("fda.allergens", "label_requirement", "US", "FDA allergen labeling", FDA_ALLERGENS,
                 text="Nine allergens must be named on food labels: milk, eggs, fish, shellfish, tree nuts, peanuts, wheat, soy and sesame. "
                      "Either in brackets after the ingredient or in a 'Contains' line.", topic="fda"),
    OfficialRule("fda.nutrition_facts_exemption", "label_requirement", "US", "Nutrition Facts small-business exemption", FDA_NUTRITION,
                 text="A company with fewer than 100 full-time employees that sells fewer than 100,000 units of a product a year in the U.S. "
                      "can skip the Nutrition Facts panel by filing a notice with FDA every year. A nutrition claim on the label ends it.",
                 topic="fda"),
    OfficialRule("fda.detention_response", "import_requirement", "US", "FDA holds a shipment - time to answer", FDA_DETENTION,
                 text="When FDA detains a shipment, answer by the date on the notice, generally 20 calendar days. You can send evidence or ask "
                      "to fix the problem. A refused shipment must be destroyed or exported within 90 days.",
                 json={"response_calendar_days": 20, "export_or_destroy_days": 90}, topic="fda"),
    OfficialRule("fda.reportable_food", "recall", "US", "FDA Reportable Food Registry", FDA_REPORTABLE,
                 text="A registered facility must report a product to FDA when there is a reasonable chance it will cause serious illness "
                      "or death.", topic="fda"),
    # ── Organic ──
    OfficialRule("organic.label_categories", "label_requirement", "US", "USDA organic label categories", ORGANIC_LABELS,
                 text="'100 percent organic' means every ingredient is organic. 'Organic' means at least 95%. 'Made with organic ...' means at "
                      "least 70%. Below 70%, organic can only be mentioned in the ingredient list.",
                 json={"organic_min_pct": "95", "made_with_min_pct": "70"}, topic="organic"),
    OfficialRule("organic.wine_sulfites", "label_requirement", "US", "Organic wine and sulfites", ORGANIC_WINE,
                 text="Wine with added sulfites can never be labeled 'organic' or carry the USDA seal. It can say 'made with organic grapes' "
                      "with up to 100 ppm. 'Organic' wine may only have natural sulfites under 10 ppm.",
                 category="wine", json={"made_with_max_ppm": 100, "organic_max_ppm": 10}, topic="organic"),
    OfficialRule("organic.alcohol_label_review", "label_requirement", "US", "Organic alcohol labels need two reviews", ORGANIC_ALCOHOL,
                 text="The organic certifier reviews the label first, then TTB reviews it as part of the COLA. The certifier's full name goes "
                      "on the label under the bottler or importer.", topic="organic"),
    OfficialRule("organic.import_certificate", "import_requirement", "US", "Organic import certificate for every shipment", ORGANIC_IMPORT,
                 text="Every organic shipment entering the U.S. needs its own electronic NOP Import Certificate, including shipments from "
                      "countries whose organic standards the U.S. accepts (Canada, EU, Japan, South Korea, Switzerland, Taiwan and the UK).",
                 topic="organic"),
    OfficialRule("organic.importer_certification", "license_requirement", "US", "Organic importers must be certified", ORGANIC_SOE,
                 text="Importers, traders and some brokers of organic products must hold their own organic certification.", topic="organic"),
    OfficialRule("organic.distributor_exemption", "license_requirement", "US", "Organic certification - distributors of sealed products", ORGANIC_EXEMPT,
                 text="A distributor that only buys, stores and sells sealed, tamper-evident products already labeled for retail does not need "
                      "certification. It must keep records for 3 years that prove the products are organic.",
                 json={"record_years": 3}, topic="organic"),
)
BY_KEY = {rule.key: rule for rule in OFFICIAL}
assert len(BY_KEY) == len(OFFICIAL)


def shown_value(rule: OfficialRule) -> str:
    return f"${rule.value}" if rule.value is not None and rule.unit == "USD" else rule.value or rule.text or ""


# Words a person might use -> the topics that answer them (English and Spanish).
_WORDS = {
    "fda": ("fda", "food facility", "facility registration", "prior notice", "fsvp", "allergen", "alergeno", "alérgeno", "nutrition",
            "nutricion", "nutrición", "coffee", "cafe", "café", "non-alcoholic", "sin alcohol", "detain", "detention", "detenido"),
    "organic": ("organic", "organico", "orgánico", "usda", "nop"),
    "hemp": ("hemp", "thc", "delta", "cbd", "cañamo", "cáñamo"),
}
_KEY_WORDS = {
    "excise": ("tax", "excise", "impuesto", "gallon", "galon", "galón"),
    "brand_registration": ("register", "registration", "registro", "registrar", "brand", "marca", "label fee"),
    "trade_practice": ("gift", "regalo", "discount", "descuento", "promotion", "promocion", "promoción", "sample", "muestra", "rebate",
                       "display", "tasting", "degustacion", "degustación", "rip"),
    "price_posting": ("price post", "posting", "price schedule", "precio"),
    "import.": ("import", "permit", "permiso", "cola", "label approval", "etiqueta"),
    "export.": ("export",),
}
_STATES = {"US-NY": ("new york", "nueva york", " ny"), "US-NJ": ("new jersey", "nueva jersey", " nj"), "US-FL": ("florida", " fl")}


def relevant(question: str, *, limit: int = 12) -> list[OfficialRule]:
    """Rules that answer a question, found by plain word matching (no AI)."""
    text = f" {question.casefold()} "
    places = {code for code, words in _STATES.items() if any(w in text for w in words)}
    topics = {t for t, words in _WORDS.items() if any(w in text for w in words)}
    prefixes = tuple(p for p, words in _KEY_WORDS.items() if any(w in text for w in words))
    out = []
    for rule in OFFICIAL:
        if places and rule.jurisdiction not in places | {"US"}:
            continue
        by_key = bool(prefixes) and rule.rule_key.startswith(prefixes)
        if rule.topic in topics or (by_key and (not places or rule.jurisdiction in places or rule.jurisdiction == "US")):
            out.append(rule)
    # The place asked about comes before the federal rule.
    return sorted(out, key=lambda r: (r.topic not in topics, r.jurisdiction not in places))[:limit]
