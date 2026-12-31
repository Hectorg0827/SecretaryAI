"""Bill-back rules and money. Pure functions, exact decimals, nothing guessed.

A claim needs two answers from the supplier arrangement: what the supplier
pays, and whether it pays by credit or check. If either is unknown the claim is
not made and the question is asked instead.
"""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Iterable, Optional

CENT = Decimal("0.01")
ZERO = Decimal("0")
OPEN = ("sent", "approved", "disputed", "part_paid")
PROOF = {"account_list": "List of accounts", "invoice_list": "List of invoices", "photos": "Photos", "signed_form": "Signed form"}
QUESTIONS = {
    "settlement_method": "Does it pay by credit or by check?",
    "pays_basis": "What does it pay: a share of the promotion, an amount per case, or a percent of sales?",
    "pays_rate": "How much does it pay?",
    "claim_deadline_days": "How many days after a promotion ends can you still claim?",
}


def key(name: object) -> str:
    return " ".join(str(name or "").split()).casefold()


def dec(value: object) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def day(value: object) -> Optional[date]:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def missing(arrangement: Optional[dict]) -> list[str]:
    """Open questions, most important first."""
    arrangement = arrangement or {}
    if arrangement.get("no_bill_backs"):
        return []
    return [f for f in QUESTIONS if arrangement.get(f) in (None, "")]


def can_claim(arrangement: Optional[dict]) -> bool:
    return not {"settlement_method", "pays_basis", "pays_rate"} & set(missing(arrangement))


def claim_by(arrangement: Optional[dict], period_end: date) -> Optional[date]:
    days = (arrangement or {}).get("claim_deadline_days")
    return period_end + timedelta(days=int(days)) if days else None


def _dollars(value: Decimal) -> str:
    """$2.50, or $2.5125 when there is more than a cent."""
    return f"${value.quantize(CENT) if value == value.quantize(CENT) else value.normalize():,f}"


def terms_text(terms: dict) -> str:
    if terms["pays_basis"] == "as_submitted":
        return "the amounts listed on each line"
    rate = format(dec(terms["pays_rate"]).normalize(), "f")
    if terms["pays_basis"] == "per_case":
        return f"{_dollars(dec(terms['pays_rate']))} per case"
    if terms["pays_basis"] == "percent_of_sales":
        return f"{rate}% of net sales"
    allowance, fixed = dec(terms.get("allowance_per_case")) or ZERO, dec(terms.get("fixed_cost")) or ZERO
    parts = ([f"{_dollars(allowance)} per case"] if allowance else []) + ([f"{_dollars(fixed)} fixed cost"] if fixed else [])
    return f"{rate}% of the promotion ({' plus '.join(parts) or 'no amount recorded'})"


def amount(terms: dict, cases: Decimal, net_sales: Decimal) -> Decimal:
    rate = dec(terms["pays_rate"])
    if terms["pays_basis"] == "per_case":
        value = cases * rate
    elif terms["pays_basis"] == "percent_of_sales":
        value = net_sales * rate / 100
    else:
        value = (cases * (dec(terms.get("allowance_per_case")) or ZERO) + (dec(terms.get("fixed_cost")) or ZERO)) * rate / 100
    return value.quantize(CENT, ROUND_HALF_UP)


def evidence(ds, *, start: date, end: date, item_ids: Iterable[str] = (), brand: str = "") -> list[dict]:
    """One line per invoice and product. Returns and credits are kept as negative lines."""
    wanted, brand = {str(i) for i in item_ids}, key(brand)
    lines: dict[tuple[str, str], dict] = {}
    for fact in ds.facts_between(start, end):
        if fact.item_id not in wanted and not (brand and key(fact.brand) == brand):
            continue
        line = lines.setdefault((fact.invoice_id, fact.item_id), {
            "invoice": fact.invoice_number or f"QuickBooks id {fact.invoice_id}", "date": fact.day.isoformat(),
            "account": ds.customers.get(fact.account_id, {}).get("name") or f"QuickBooks customer {fact.account_id}",
            "product": ds.catalog[fact.item_id].name if fact.item_id in ds.catalog else fact.item_id,
            "cases": ZERO, "net_sales": ZERO})
        line["cases"] += fact.cases
        line["net_sales"] += fact.net_sales
    return sorted(lines.values(), key=lambda l: (l["date"], l["account"], l["invoice"], l["product"]))


def totals(lines: list[dict]) -> tuple[Decimal, Decimal]:
    return sum((l["cases"] for l in lines), ZERO), sum((l["net_sales"] for l in lines), ZERO)


def show(value: object) -> str:
    return f"${dec(value).quantize(CENT):,}"


def letter(claim: dict, company: str) -> str:
    accounts = len({l["account"] for l in claim["evidence"]})
    pay = "a credit to our account" if claim["settlement_method"] == "credit" else "a check"
    cases = f"{dec(claim['cases']).normalize():,f}"
    sold = f"Cases sold: {cases} across {accounts} accounts" if dec(claim["cases"]) > 0 else f"Lines: {len(claim['evidence'])}"
    proof = [PROOF[p].lower() for p in claim["terms"].get("proof_required") or [] if p in PROOF]
    return "\n".join([
        f"Bill back {claim['claim_number']}: {claim['title']}", "",
        f"Period: {claim['period_start']} to {claim['period_end']}",
        sold,
        f"Agreed terms: {terms_text(claim['terms'])}",
        f"Amount due: {show(claim['claimed_amount'])}", "",
        f"Please settle this by {pay} and put {claim['claim_number']} on it so we can match it.",
        f"Proof included: {', '.join(proof)}." if proof else "The list of accounts and invoices is included.",
        "", company])


def claim_references(document: dict) -> set[str]:
    text = f"{document.get('reference') or ''} {document.get('memo') or ''}".upper()
    return set(re.findall(r"(?<![A-Z0-9])BB-[0-9A-F]{8}(?![A-Z0-9])", text))


def matches(claim: dict, received: list[dict], used: dict[tuple[str, str], Decimal]) -> list[dict]:
    """QuickBooks credits and checks that look like payment of this claim.

    Only suggestions: a person confirms. ``used`` is what other claims already
    took from each document.
    """
    remaining = dec(claim["claimed_amount"]) - (dec(claim["received_amount"]) or ZERO)
    sent, found = day(claim.get("sent_on")), []
    for row in received:
        total = dec(row.get("amount"))
        if total is None or total <= 0:
            continue
        free = total - used.get((row["kind"], row["id"]), ZERO)
        references = claim_references(row)
        if references and references != {claim["claim_number"]}:
            continue
        named = bool(references)
        when = day(row.get("date"))
        same_supplier = key(row.get("supplier")) == key(claim["supplier_ref"])
        if free <= 0 or not (named or (same_supplier and when and sent and when >= sent)):
            continue
        why = ("It names this claim" if named else "Same supplier and the exact amount" if free == remaining else "Same supplier, different amount")
        found.append({"kind": row["kind"], "id": row["id"], "date": row.get("date"), "reference": row.get("reference") or row["id"],
                      "amount": str(free.quantize(CENT)), "why": why, "strong": named or free == remaining})
    return sorted(found, key=lambda m: (not m["strong"], str(m["date"] or "")))[:10]


# ── Many suppliers at once ────────────────────────────────────────────────

_HEADERS = {
    "supplier_ref": ("supplier", "vendor", "supplier name", "vendor name", "proveedor", "suplidor", "nombre"),
    "settlement_method": ("credit or check", "settlement", "pays by", "method", "credito o cheque", "forma de pago", "metodo"),
    "per_case": ("per case", "$ per case", "amount per case", "por caja", "$ por caja"),
    "promotion_share": ("% of promotion", "share", "supplier share", "% de la promocion", "porcentaje de la promocion"),
    "percent_of_sales": ("% of sales", "percent of sales", "% de ventas"),
    "claim_deadline_days": ("claim deadline", "deadline days", "days to claim", "deadline", "dias para reclamar", "plazo"),
    "usual_pay_days": ("pay days", "usual pay days", "days to pay", "dias de pago"),
    "contact_name": ("contact", "contact name", "contacto"),
    "contact_email": ("email", "contact email", "correo", "correo electronico"),
}
_METHOD = {"credit": "credit", "credit memo": "credit", "credito": "credit", "nota de credito": "credit",
           "check": "check", "cheque": "check", "ck": "check"}


def _plain(text: object) -> str:
    folded = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%$ ]", " ", folded.lower())).strip()


def read_table(text: str) -> dict:
    """Pasted or CSV rows → arrangements to review. Unreadable cells are reported, not guessed."""
    sample = text.strip("\ufeff\r\n")
    delimiter = max("\t;,", key=sample.split("\n", 1)[0].count)
    table = [r for r in csv.reader(io.StringIO(sample), delimiter=delimiter) if any(c.strip() for c in r)]
    if len(table) < 2:
        raise ValueError("Include the column titles and at least one supplier")
    if len(table) > 2001:
        raise ValueError("Use at most 2,000 suppliers at a time")
    lookup = {alias: field for field, names in _HEADERS.items() for alias in names}
    columns = {i: lookup[_plain(h)] for i, h in enumerate(table[0]) if _plain(h) in lookup}
    if "supplier_ref" not in columns.values() or len(set(columns.values())) != len(columns):
        raise ValueError("The first row needs one column called Supplier, and no repeated columns")
    rows, problems, seen = [], [], set()
    for number, cells in enumerate(table[1:], start=2):
        raw = {field: cells[i].strip() for i, field in columns.items() if i < len(cells) and cells[i].strip()}
        name = " ".join(raw.get("supplier_ref", "").split())
        if not name or len(name) > 120 or key(name) in seen:
            problems.append({"row": number, "reason": "the supplier is blank, repeated or too long"})
            continue
        seen.add(key(name))
        row: dict = {"supplier_ref": name}
        bad = []
        if "settlement_method" in raw:
            method = _METHOD.get(_plain(raw["settlement_method"]))
            row.update({"settlement_method": method} if method else {})
            bad += [] if method else ["credit or check"]
        given = [b for b in ("per_case", "promotion_share", "percent_of_sales") if b in raw]
        if len(given) > 1:
            bad.append("more than one amount")
        elif given:
            rate = dec(raw[given[0]].replace("$", "").replace("%", "").replace(",", ".").strip()) \
                if raw[given[0]].count(",") + raw[given[0]].count(".") <= 1 else None
            if rate is None or rate <= 0 or (given[0] != "per_case" and rate > 100) or rate >= 100000:
                bad.append("the amount")
            else:
                row.update(pays_basis=given[0], pays_rate=str(rate))
        for field, high in (("claim_deadline_days", 730), ("usual_pay_days", 365)):
            if field in raw:
                if raw[field].isascii() and raw[field].isdigit() and 1 <= int(raw[field]) <= high:
                    row[field] = int(raw[field])
                else:
                    bad.append(field.replace("_", " "))
        if "contact_name" in raw:
            row["contact_name"] = raw["contact_name"][:120]
        if "contact_email" in raw:
            if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", raw["contact_email"]) and len(raw["contact_email"]) <= 254:
                row["contact_email"] = raw["contact_email"]
            else:
                bad.append("the email")
        if bad:
            problems.append({"row": number, "reason": f"{name}: could not read {', '.join(bad)}"})
        rows.append(row)
    return {"rows": rows, "problems": problems}
