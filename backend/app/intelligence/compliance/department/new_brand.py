"""Opens the compliance file for a new product: every step, in order.

A plan is a list of tracker items for people to work through. It files and
sends nothing. Steps come from the rules in ``official.py``.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Optional

from app.intelligence.pricing.rate_library import TAX_CLASS_CATEGORY

STATE_NAMES = {"NY": "New York", "NJ": "New Jersey", "FL": "Florida"}

# What to ask the supplier for, per step: (English, Spanish).
ASK_SUPPLIER = {
    "fda_facility_registration": ("The producer's FDA food facility registration number",
                                  "El número de registro FDA de la planta del productor"),
    "cola_application": ("Final label artwork, front and back, and the exact alcohol percentage",
                         "El arte final de la etiqueta, frente y dorso, y el porcentaje exacto de alcohol"),
    "formula_approval": ("The full ingredient list and a description of how it is made",
                         "La lista completa de ingredientes y una descripción del proceso"),
    "fda_food_label": ("Ingredient list, nutrition information and allergens",
                       "Lista de ingredientes, información nutricional y alérgenos"),
    "fsvp_program": ("Food safety plan, and your latest audit or lab results",
                     "El plan de seguridad alimentaria y la auditoría o los análisis más recientes"),
    "state_brand_registration": ("A signed letter naming us as your distributor or importer for each state",
                                 "Una carta firmada que nos nombre distribuidor o importador en cada estado"),
    "organic_certificate": ("The current organic certificate and the name of the certifier",
                            "El certificado orgánico vigente y el nombre de la certificadora"),
    "organic_import_certificate": ("An NOP Import Certificate from your certifier for each shipment",
                                   "Un certificado de importación NOP de su certificadora para cada envío"),
    "hemp_coa": ("A lab certificate for each lot showing total THC per container",
                 "Un certificado de laboratorio por lote con el THC total por envase"),
}


def plan(*, brand: str, tax_class: str, abv: Optional[Decimal], imported: bool, states: list[str],
         organic: bool, hemp: bool, flavored: bool) -> dict:
    """Ordered steps plus warnings. ``after`` names the steps that must finish first."""
    category = "hemp_thc" if hemp else TAX_CLASS_CATEGORY.get(tax_class, "non_alcoholic")
    alcohol = tax_class != "non_alcoholic"
    wine_under_7 = category == "wine" and abv is not None and abv < 7
    steps: list[dict] = []
    warnings: list[str] = []

    def add(item_type: str, title: str, after: tuple[str, ...] = (), state: Optional[str] = None) -> None:
        steps.append({"item_type": item_type, "title": f"{brand}: {title}"[:200], "after": list(after),
                      "jurisdiction_code": f"US-{state}" if state else "US", "product_category": category})

    if hemp:
        warnings.append("Hemp THC: since December 11, 2026 federal law allows only 0.4 mg of total THC per container. In New Jersey, "
                        "alcohol wholesalers may not sell stronger hemp drinks. Talk to a lawyer before you buy stock.")
        add("hemp_coa", "THC lab certificate for each lot")
    if alcohol and category == "wine" and abv is None:
        warnings.append("Add the alcohol percentage. Wine under 7% follows different label rules.")
    if imported:
        if alcohol:
            add("ttb_importer_permit", "federal importer permit on file")
        add("fda_facility_registration", "producer registered with FDA")
        if not alcohol:
            add("fsvp_program", "foreign supplier verification program")
    if organic:
        add("organic_certificate", "organic certificate checked")
        add("organic_label_review", "label approved by the organic certifier", ("organic_certificate",))
    label_after = ("organic_label_review",) if organic else ()
    if alcohol and not wine_under_7:
        if flavored:
            add("formula_approval", "TTB formula approval")
            label_after += ("formula_approval",)
        add("cola_application", "federal label approval (COLA)", (("ttb_importer_permit",) if imported else ()) + label_after)
    else:
        add("fda_food_label", "FDA food label", label_after)
    label_step = steps[-1]["item_type"]
    if alcohol:
        for state in states:
            name = STATE_NAMES.get(state, state)
            if state == "NY" and category == "wine" and abv is not None and abv > 7:
                add("label_checklist", "New York appointment letter kept with the COLA", (label_step,), state)
            else:
                add("state_brand_registration", f"{name} brand registration", (label_step,), state)
    if imported:
        if organic:
            add("organic_import_certificate", "organic import certificate for the first shipment", ("organic_certificate",))
        add("fda_prior_notice", "FDA prior notice for the first shipment", ("fda_facility_registration", label_step))
    return {"steps": steps, "warnings": warnings}


def supplier_email(*, brand: str, steps: list[dict], language: str, sender: str = "") -> dict:
    """A request for the missing documents, for a person to review and send."""
    spanish = language == "es"
    asks = []
    for step in steps:
        pair = ASK_SUPPLIER.get(step["item_type"])
        if pair and pair[spanish] not in asks:
            asks.append(pair[spanish])
    bullets = "\n".join(f"- {a}" for a in asks)
    if spanish:
        subject = f"{brand}: documentos para el registro en Estados Unidos"
        body = (f"Hola:\n\nEstamos preparando el registro de {brand} para venderlo en Estados Unidos. Para avanzar sin demoras "
                f"necesitamos lo siguiente:\n\n{bullets}\n\nSi algo todavía no está listo, díganos la fecha aproximada y seguimos "
                f"con el resto.\n\nGracias,\n{sender}")
    else:
        subject = f"{brand}: documents for U.S. registration"
        body = (f"Hello,\n\nWe are getting {brand} registered for sale in the United States. To keep it moving, we need the "
                f"following from you:\n\n{bullets}\n\nIf something is not ready yet, let us know when to expect it and we will start "
                f"on the rest.\n\nThank you,\n{sender}")
    return {"subject": subject, "body": body.rstrip(), "asks": asks}


def missing_for(steps: list[dict]) -> list[str]:
    return [ASK_SUPPLIER[t][0] for t in dict.fromkeys(s["item_type"] for s in steps) if t in ASK_SUPPLIER]
