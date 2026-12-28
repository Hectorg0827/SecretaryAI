"""Evidence-based suggestions only. No mail, ledger or task writes.

Call with the company's authorized invoice snapshot, never a cross-company
collection. Message text, subject, filenames and extracted values are untrusted.
No email can confirm payment, change a bank account or grant an approval.
"""
from __future__ import annotations

import csv
import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from email.utils import parsedate_to_datetime


def _fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower())
                   if not unicodedata.combining(c))


def _anchor(row, today):
    for key in ("received_at", "created_at"):
        value = str(row.get(key) or "")
        for parse in (datetime.fromisoformat, parsedate_to_datetime):
            try:
                return parse(value).date()
            except (ValueError, TypeError, OverflowError, IndexError):
                continue
    return today


_WEEK = "monday tuesday wednesday thursday friday saturday sunday lunes martes miercoles jueves viernes sabado domingo".split()
_DAY = re.compile(r"\b(today|hoy|tomorrow|manana|" + "|".join(_WEEK) + r")\b")


_MONTHS = ("january february march april may june july august september october november december "
           "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre").split()
_MONTH = "|".join(_MONTHS)


def _due(text, anchor):
    # Don't convert ambiguous dates or arbitrarily choose between deadlines.
    dates = set()
    try:
        for day in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text):
            dates.add(date.fromisoformat(day))
        for month, day, year in re.findall(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", text):
            if int(month) <= 12 and int(day) <= 12 and month != day:
                return None
            if int(month) > 12:
                day, month = month, day
            dates.add(date(int(year), int(month), int(day)))
        for name, day, year in re.findall(r"\b(" + _MONTH + r") (\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?\b", text):
            month = _MONTHS.index(name) % 12 + 1
            dates.add(date(int(year or anchor.year + (month < anchor.month)), month, int(day)))
        for day, name, year in re.findall(r"\b(\d{1,2}) (?:de )?(" + _MONTH + r")(?: (?:de )?(\d{4}))?\b", text):
            month = _MONTHS.index(name) % 12 + 1
            dates.add(date(int(year or anchor.year + (month < anchor.month)), month, int(day)))
        if dates:
            return next(iter(dates)) if len(dates) == 1 else None
        for token in _DAY.findall(text):
            if token in _WEEK:
                delta = (_WEEK.index(token) - anchor.weekday()) % 7
                if delta == 0 and re.search(r"\b(?:next|proximo) " + token, text):
                    delta = 7
            else:
                delta = int(token in ("tomorrow", "manana"))
            dates.add(anchor + timedelta(days=delta))
    except (ValueError, OverflowError):
        return None
    return next(iter(dates)) if len(dates) == 1 else None


def _review_date(day):
    for _ in range(2):
        day += timedelta(days=1)
        while day.weekday() >= 5:
            day += timedelta(days=1)
    return day


_NUMBER = r"((?:\d{1,3}(?:,\d{3}){1,3}|\d{1,10})(?:\.\d{1,2})?)(?!\d|[.,]\d|%)"
_DOLLAR = r"(?<![\w-])(?:\$|usd)\s*" + _NUMBER
_INVOICE = re.compile(r"\b(?:invoice|inv|factura)\s{0,6}(?:(?:number|no\.?|numero)\s{0,6})?[:#-]?\s{0,6}([a-z0-9][a-z0-9/-]{0,39})\b")


def _one(pattern, text):
    values = re.findall(pattern, text)
    return Decimal(values[0].replace(",", "")) if len(values) == 1 else None


def _value(text, label):
    return _one(r"\b(?:" + label + r")\b[ \t]{0,6}(?:[:=]|is|de)?[ \t]{0,6}(?:\$|usd)?[ \t]{0,6}" + _NUMBER, text)


def _round(value):
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _records(extracted):
    """Recognize bounded rectangular tables from mail_scan, with no formula evaluation."""
    lines = [line for line in extracted.splitlines() if line.strip()]
    if not 2 <= len(lines) <= 101:
        return []
    for delimiter in ("|", ",", ";", "\t"):
        if delimiter not in lines[0]:
            continue
        try:
            header, *data = list(csv.reader(lines, delimiter=delimiter, strict=True))
        except (ValueError, csv.Error):
            continue
        header = [name.strip() for name in header]
        if not 2 <= len(header) <= 30 or len(set(header)) != len(header):
            continue
        if any(len(row) != len(header) for row in data):
            continue
        return ["\n".join(f"{name}: {cell.strip()}" for name, cell in zip(header, row))
                for row in data]
    return []


def _margin(text):
    old = _value(text, "old cost|current cost|costo anterior|costo actual")
    new = _value(text, "new cost|nuevo costo|costo nuevo")
    sale = _value(text, "selling price|wholesale price|precio de venta")
    if old and new and sale:
        before = _round(100 * (sale - old) / sale)
        after = _round(100 * (sale - new) / sale)
        return f"Reported costs imply {before}% → {after}% gross margin at the stated selling price. Verify units and landed costs."
    return ""


def _claim(text):
    total = _value(text, "claim total|total claim|billback total|total a cobrar|total de reembolso")
    if total:
        return total, "Reported claim total. Check against the agreement and prior claims."
    hours = _value(text, "hours|horas")
    rate = _value(text, "hourly rate|tarifa por hora")
    if hours and rate and hours <= 24 and rate <= 10000:
        return hours * rate, f"Labor estimate only, {hours} hours × {rate}. Check the approved rate and sample costs."
    return None, "Check sample quantities, hours, rates and prior claims."


def _reconcile(text, row, invoices):
    numbers = {n for n in _INVOICE.findall(text) if re.search(r"\d", n)}
    if len(numbers) != 1:
        return "Confirm the invoice number and customer before matching."
    if invoices is None:
        return "Accounting data unavailable. Verify the ledger."
    candidates = []
    for invoice in invoices:
        get = invoice.get if isinstance(invoice, dict) else vars(invoice).get
        if get("company_id") and get("company_id") != row.get("company_id"):
            continue
        number = get("number") or get("invoice_number") or get("DocNumber") or get("doc_number")
        if str(number or "").strip().lower() in numbers:
            candidates.append(invoice)
    if len(candidates) != 1:
        return "No unique invoice in the available snapshot. Verify manually."
    invoice = candidates[0]
    fields = invoice if isinstance(invoice, dict) else vars(invoice)
    if fields.get("customer_email") and _fold(fields["customer_email"]) != _fold(row.get("from_email")):
        return "Invoice number found, but sender differs. Verify identity independently."
    try:
        balance = Decimal(str(fields.get("balance", fields.get("Balance"))))
        if balance.is_finite() and 0 <= balance < 10**13:
            currency = str(fields.get("currency") or "")
            unit = currency + " " if re.fullmatch("[A-Z]{3}", currency) else ""
            return f"Possible invoice match #{next(iter(numbers))}. Snapshot balance {unit}{balance:.2f}. Verify customer and payment application."
    except InvalidOperation:
        pass
    return "Possible invoice match. Confirm balance and customer manually."


# One case per message and event type. Static actions keep mailbox content out
# of instructions. A high-risk routing change takes precedence over all others.
_RULES = {
    "risk": ("Accounting", "Verify payment instructions",
             "Stop payment changes. Contact a known representative independently and check for duplicate billing.",
             r"(?:new|updated?|changed?|different) (?:bank|wire|ach|payment instructions|routing)|(?:bank|wire|ach|payment) (?:details|instructions|account) (?:have )?changed|routing number|duplicate invoice|nueva cuenta|cambio de cuenta|datos bancarios|factura duplicada"),
    "payment": ("Accounting", "Check collection or remittance",
                "Reconcile open invoices and credits before following up. A promise or remittance is not proof of payment.",
                r"payment|remittance|will wire|sending a check|we paid|paid invoice|we[’']ll pay|past due|overdue invoice|will pay|will (?:send|wire) (?:you )?(?=\$|usd)|pago|pagaremos|pagare|transferencia|cheque|factura vencida"),
    "billback": ("Accounting", "Prepare supplier claim",
                 "Match the promotion to the supplier agreement, check samples and hours, then submit the claim for review.",
                 r"bill[ -]?backs?|promotional (?:expenses|activity)|promo expenses|reporte promocional|promotion(?:al)? reports?|promo report|tasting report|demo report|supplier reimbursement|reporte de promociones?|reporte de promocion|degustacion|informe promocional"),
    "pricing": ("Purchasing", "Review supplier pricing",
                "Compare landed cost, current margins and open orders before proposing new prices.",
                r"price (?:increase|change|list)|cost increase|new (?:cost|pricing|prices)|lista de precios|aumento de precios?|nuevos precios|nuevo costo|costo nuevo"),
    "order": ("Sales", "Validate purchase order",
              "Check quantities, account pricing, stock and credit before preparing the sales order.",
              r"purchase order|po\s*#?\d+|new order|place an order|re-?order|orden de compra|pedido"),
    "logistics": ("Logistics", "Review shipping update",
                  "Verify the shipment, arrival window, required documents and receiving appointment.",
                  r"shipment|delivery appointment|bill of lading|demurrage|container|freight|eta|contenedor|embarque|aduana|cita de entrega"),
    "opportunity": ("Sales", "Prepare a quote",
                    "Check inventory, customer pricing and terms. Prepare a quote and schedule a follow-up.",
                    r"quot(?:e|ation)|do you (?:carry|sell|have)|(?:send|share|request) (?:me |us |your ){0,2}(?:pricing|prices|price list)|cotizacion|cotizar|me interesa|me puede enviar los precios"),
    "compliance": ("Compliance", "Review regulatory deadline",
                   "Verify the notice and deadline with the issuing agency.",
                   r"license renewal|license expires|compliance notice|renovacion de licencia"),
    "service": ("Customer service", "Resolve customer issue",
                "Check delivery evidence and disputed quantities before proposing a credit or response.",
                r"damaged|missing cases|complaint|refund|short shipped|dispute|reclamo|danado|faltan cajas|queja"),
    "document": ("Accounting", "Review business document",
                 "Check the extracted details, references and duplicates against the original.",
                 r"invoices?|facturas?|credit memo|nota de credito|statement of account|estado de cuenta|depletion report|packing list"),
    "commitment": ("Operations", "Track a commitment",
                   "Confirm the owner and deadline. Check for fulfillment before sending a reminder.",
                   r"(?:i|we)(?: will|[’']ll) (?:send|deliver|provide|submit|confirm|share|forward|call|follow up)|prometo|enviare|enviaremos|mandare|mandaremos|confirmaremos"),
    "waiting": ("Operations", "Check for a reply",
                "Check the conversation for a response before preparing a reminder.",
                r"please (?:confirm|send|reply|provide|review)|could you|can you|awaiting|waiting for|please advise|por favor|favor de|quedo pendiente|me confirmas|puedes enviar"),
}
_CATEGORY = {"order": "order", "shipping_broker": "logistics", "customer_problem": "service",
             "supplier_update": "pricing", "compliance": "compliance"}


def analyze(row: dict, today: date, invoices: list[dict] | None = None) -> list[dict]:
    """Produce review suggestions from one normalized triage row."""
    if row.get("status", "open") != "open":
        return []
    body = _fold(str(row.get("snippet") or row.get("body_text") or "")[:20000])
    body = re.split(r"(?m)^(?:>|on .{1,200} wrote:|el .{1,200} escribio:|---+\s*original message)", body, 1)[0]
    names = " ".join(str(n)[:255] for n in (row.get("attachment_names") or [])[:25])
    extracted = _fold(str(row.get("extracted_text") or "")[:24000])
    records = _records(extracted)
    text = "\n".join((_fold(str(row.get("subject") or "")[:998]), body, extracted))
    scan = text + "\n" + _fold(names).replace("_", " ")
    sent = row.get("direction") == "sent"
    anchor = _anchor(row, today)
    deadline = _due(text, anchor)
    matched = {k for k, (_, _, _, pattern) in _RULES.items()
               if re.search(r"\b(?:" + pattern + r")(?![a-z0-9])", scan)}
    if records and _value(records[0], "hours|horas") and _value(records[0], "hourly rate|tarifa por hora"):
        matched.add("billback")
    if "risk" in matched:
        matched = {"risk"}
    elif sent:
        matched &= {"waiting", "commitment"}
        if not matched and re.search(r"\b(?:quote|quotation|proposal|cotizacion|propuesta)\b", text):
            matched.add("waiting")
    else:
        matched.discard("waiting")
        if "opportunity" in matched and re.search(r"send|share|solicito|enviar", text):
            matched.discard("pricing")
        if matched - {"document", "commitment"}:
            matched -= {"document", "commitment"}
        category = _CATEGORY.get(row.get("category"))
        if not matched and category:
            matched.add(category)
        if not matched and names:
            if re.search(r"\.(?:pdf|xlsx?|csv)\b", names.lower()):
                matched.add("document")
    result = []
    for kind, (department, title, action, _) in _RULES.items():
        if kind not in matched:
            continue
        due = deadline
        amount = None
        evidence = "Review the original message. This is an unverified suggestion."
        if kind == "payment":
            amount = _one(_DOLLAR, text)
            evidence = _reconcile(text, row, invoices)
        elif kind == "billback":
            amount, evidence = _claim(text)
            if amount is None and records:
                claims = [_claim(record) for record in records]
                if all(value is not None for value, _ in claims):
                    if len(claims) == 1:
                        amount, evidence = claims[0]
                    elif all(note.startswith("Labor estimate") for _, note in claims):
                        amount = sum(value for value, _ in claims)
                        evidence = f"Labor estimate across {len(claims)} reported rows. Verify hours, rates and duplicates."
        elif kind == "pricing":
            evidence = _margin(text) or evidence
            if records:
                margins = [f"Row {idx}: {value}" for idx, record in enumerate(records, 2)
                           if (value := _margin(record))]
                if margins:
                    evidence = " ".join(margins[:3])
        elif kind in ("waiting", "opportunity") and not due and anchor.year < 9999:
            due = _review_date(anchor)
            evidence = "Suggested review after two weekdays, not a promised deadline."
        elif kind == "risk":
            evidence = "Potential payment or billing risk. Do not rely on contact information from this message."
        urgent = (kind in {"risk", "service", "order"} or (due and due <= today)
                  or row.get("priority") == "high"
                  or re.search(r"\b(urgent|urgente|delayed|overdue|demurrage|vencido|retraso)\b", scan))
        result.append({
            "kind": kind, "department": department, "title": title,
            "priority": "high" if urgent else "normal", "next_action": action,
            "due_date": due.isoformat() if due else None,
            "amount": _round(amount) if amount is not None else None,
            "evidence": evidence,
        })
    return result
