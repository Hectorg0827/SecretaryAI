"""
Lot / batch traceability: supplier → receipt → customer invoice.

* Receipt: each received lot becomes an append-only ``receipt`` movement
  (supplier, PO, shipment, receipt reference, expiry).
* Sale: an invoice line is allocated to specific lots (FEFO — earliest expiry
  first, then oldest receipt — unless the caller names the lot). Each slice
  becomes a ``sale_allocation`` movement naming customer + invoice.
* Recall: "which lot went to which customer" — every receipt and every sale of
  a lot, plus what is still on hand, exportable as CSV.

Quantities are exact ``Decimal``. Nothing is invented: if lot-tracked stock
cannot cover an invoice line, the uncovered quantity is reported as
``unallocated`` instead of being assigned to a guessed lot. Movements are
stored in ``inventory_lot_movements`` (append-only, RESTRICT on company delete,
migration 20261221071000).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Optional

log = logging.getLogger(__name__)

TABLE = "inventory_lot_movements"
PAGE_SIZE = 500
MAX_ROWS = 100_000
INBOUND = {"receipt", "customer_return"}
OUTBOUND = {"sale_allocation", "adjustment_out"}
MOVEMENT_TYPES = INBOUND | OUTBOUND


class LotError(ValueError):
    pass


def to_qty(value: Any) -> Decimal:
    try:
        q = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise LotError("quantity must be a number") from None
    if not q.is_finite() or q <= 0:
        raise LotError("quantity must be greater than zero")
    return q.quantize(Decimal("0.0001"))


def _norm(text: Any) -> str:
    return str(text or "").strip()


@dataclass(frozen=True)
class LotMovement:
    company_id: str
    movement_type: str
    sku: str
    lot_code: str
    quantity_cases: Decimal
    occurred_on: date
    source_system: str
    expiry_date: Optional[date] = None
    supplier_id: str = ""
    supplier_name: str = ""
    shipment_id: str = ""
    po_number: str = ""
    receipt_ref: str = ""
    customer_id: str = ""
    customer_name: str = ""
    invoice_ref: str = ""
    invoice_line_ref: str = ""
    recorded_by: str = ""
    idempotency_key: str = ""

    def __post_init__(self):
        if self.movement_type not in MOVEMENT_TYPES:
            raise LotError(f"unknown movement type {self.movement_type!r}")
        if not _norm(self.sku) or not _norm(self.lot_code):
            raise LotError("sku and lot are required")
        if not isinstance(self.quantity_cases, Decimal) or not self.quantity_cases.is_finite() \
                or self.quantity_cases <= 0:
            raise LotError("quantity must be a positive Decimal")
        if self.movement_type == "receipt" and not (self.receipt_ref and (self.supplier_id or self.supplier_name)):
            raise LotError("a receipt needs a receipt reference and supplier")
        if self.movement_type in ("sale_allocation", "customer_return") and not (
                self.customer_id and self.invoice_ref):
            raise LotError("a sale needs a customer and invoice")
        if not self.idempotency_key:
            object.__setattr__(self, "idempotency_key", self._key())

    def _key(self) -> str:
        basis = json.dumps([self.company_id, self.movement_type, self.sku.upper(), self.lot_code.upper(),
                            str(self.quantity_cases), self.occurred_on.isoformat(), self.receipt_ref,
                            self.customer_id, self.invoice_ref, self.invoice_line_ref])
        return hashlib.sha256(basis.encode()).hexdigest()[:40]

    @property
    def key(self) -> tuple[str, str]:
        return (self.sku.strip().upper(), self.lot_code.strip().upper())

    @property
    def signed_qty(self) -> Decimal:
        return self.quantity_cases if self.movement_type in INBOUND else -self.quantity_cases

    def to_row(self) -> dict:
        return {
            "company_id": self.company_id, "movement_type": self.movement_type,
            "sku": self.sku.strip(), "lot_code": self.lot_code.strip(),
            "quantity_cases": str(self.quantity_cases), "occurred_on": self.occurred_on.isoformat(),
            "expiry_date": self.expiry_date.isoformat() if self.expiry_date else None,
            "supplier_id": self.supplier_id, "supplier_name": self.supplier_name,
            "shipment_id": self.shipment_id, "po_number": self.po_number, "receipt_ref": self.receipt_ref,
            "customer_id": self.customer_id, "customer_name": self.customer_name,
            "invoice_ref": self.invoice_ref, "invoice_line_ref": self.invoice_line_ref,
            "source_system": self.source_system, "recorded_by": self.recorded_by,
            "idempotency_key": self.idempotency_key,
        }

    @classmethod
    def from_row(cls, row: dict) -> "LotMovement":
        def _d(v):
            return date.fromisoformat(str(v)[:10]) if v else None
        return cls(
            company_id=str(row["company_id"]), movement_type=row["movement_type"], sku=row["sku"],
            lot_code=row["lot_code"], quantity_cases=Decimal(str(row["quantity_cases"])),
            occurred_on=_d(row["occurred_on"]), source_system=row.get("source_system", ""),
            expiry_date=_d(row.get("expiry_date")),
            **{k: row.get(k) or "" for k in (
                "supplier_id", "supplier_name", "shipment_id", "po_number", "receipt_ref", "customer_id",
                "customer_name", "invoice_ref", "invoice_line_ref", "recorded_by")},
            idempotency_key=row.get("idempotency_key", ""),
        )


@dataclass
class AllocationResult:
    movements: list[LotMovement]          # NEW movements to persist
    unallocated_cases: Decimal
    already_recorded: list[LotMovement] = field(default_factory=list)  # earlier saves of this line

    def to_dict(self) -> dict:
        return {
            "allocations": [{"lot_code": m.lot_code, "quantity_cases": str(m.quantity_cases),
                             "expiry_date": m.expiry_date.isoformat() if m.expiry_date else None,
                             "previously_recorded": m in self.already_recorded}
                            for m in [*self.already_recorded, *self.movements]],
            "newly_recorded": len(self.movements),
            "unallocated_cases": str(self.unallocated_cases),
            "fully_traced": self.unallocated_cases == 0,
        }


class LotBalanceConflict(LotError):
    """The database refused an outbound movement: the lot no longer has enough stock."""


@dataclass
class RecallReport:
    sku: str
    lot_code: str
    receipts: list[LotMovement] = field(default_factory=list)
    customer_shipments: list[LotMovement] = field(default_factory=list)
    returns: list[LotMovement] = field(default_factory=list)
    other_outbound: list[LotMovement] = field(default_factory=list)

    @property
    def received(self) -> Decimal:
        return sum((m.quantity_cases for m in self.receipts), Decimal(0))

    @property
    def sold(self) -> Decimal:
        return sum((m.quantity_cases for m in self.customer_shipments), Decimal(0))

    @property
    def on_hand(self) -> Decimal:
        inbound = self.received + sum((m.quantity_cases for m in self.returns), Decimal(0))
        return inbound - self.sold - sum((m.quantity_cases for m in self.other_outbound), Decimal(0))

    def customers(self) -> list[dict]:
        by: dict[str, dict] = {}
        for m in self.customer_shipments:
            c = by.setdefault(m.customer_id, {"customer_id": m.customer_id, "customer_name": m.customer_name,
                                              "quantity_cases": Decimal(0), "invoices": []})
            c["quantity_cases"] += m.quantity_cases
            if m.invoice_ref not in c["invoices"]:
                c["invoices"].append(m.invoice_ref)
        for m in self.returns:
            if m.customer_id in by:
                by[m.customer_id]["quantity_cases"] -= m.quantity_cases
        return sorted(by.values(), key=lambda c: (-c["quantity_cases"], c["customer_id"]))

    def to_dict(self) -> dict:
        return {
            "sku": self.sku, "lot_code": self.lot_code,
            "found": bool(self.receipts or self.customer_shipments),
            "received_cases": str(self.received), "sold_cases": str(self.sold),
            "on_hand_cases": str(self.on_hand),
            "suppliers": sorted({m.supplier_name or m.supplier_id for m in self.receipts}),
            "receipts": [{"receipt_ref": m.receipt_ref, "supplier": m.supplier_name or m.supplier_id,
                          "po_number": m.po_number, "shipment_id": m.shipment_id,
                          "received_on": m.occurred_on.isoformat(), "quantity_cases": str(m.quantity_cases),
                          "expiry_date": m.expiry_date.isoformat() if m.expiry_date else None}
                         for m in self.receipts],
            "customers": [dict(c, quantity_cases=str(c["quantity_cases"])) for c in self.customers()],
            "shipments_to_customers": [
                {"customer_id": m.customer_id, "customer_name": m.customer_name, "invoice_ref": m.invoice_ref,
                 "invoice_line_ref": m.invoice_line_ref, "shipped_on": m.occurred_on.isoformat(),
                 "quantity_cases": str(m.quantity_cases)} for m in self.customer_shipments],
            "source_note": "Built only from recorded lot movements. Sales recorded without a lot are not included.",
        }

    def to_csv(self) -> str:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["sku", "lot_code", "movement", "date", "party_id", "party_name", "document", "po_number",
                    "quantity_cases"])

        def safe(v: str) -> str:
            # Spreadsheet formula injection guard for untrusted names.
            return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v
        for m in self.receipts:
            w.writerow([self.sku, self.lot_code, "receipt", m.occurred_on.isoformat(), safe(m.supplier_id),
                        safe(m.supplier_name), safe(m.receipt_ref), safe(m.po_number), str(m.quantity_cases)])
        for m in self.customer_shipments:
            w.writerow([self.sku, self.lot_code, "sold_to_customer", m.occurred_on.isoformat(), safe(m.customer_id),
                        safe(m.customer_name), safe(m.invoice_ref), "", str(m.quantity_cases)])
        for m in self.returns:
            w.writerow([self.sku, self.lot_code, "customer_return", m.occurred_on.isoformat(), safe(m.customer_id),
                        safe(m.customer_name), safe(m.invoice_ref), "", str(m.quantity_cases)])
        w.writerow([self.sku, self.lot_code, "on_hand", "", "", "", "", "", str(self.on_hand)])
        return buf.getvalue()


class LotLedger:
    def __init__(self, company_id: str, movements: Iterable[LotMovement] = ()):
        self.company_id = company_id
        self.movements: list[LotMovement] = []
        self._keys: set[str] = set()
        for m in movements:
            self.add(m)

    def add(self, m: LotMovement) -> bool:
        if m.company_id != self.company_id:
            raise LotError("movement belongs to a different company")
        if m.idempotency_key in self._keys:
            return False
        self._keys.add(m.idempotency_key)
        self.movements.append(m)
        return True

    def balances(self, sku: Optional[str] = None) -> dict[tuple[str, str], Decimal]:
        out: dict[tuple[str, str], Decimal] = {}
        for m in self.movements:
            if sku and m.key[0] != sku.strip().upper():
                continue
            out[m.key] = out.get(m.key, Decimal(0)) + m.signed_qty
        return out

    def _lot_meta(self, key: tuple[str, str]) -> tuple[Optional[date], date]:
        receipts = [m for m in self.movements if m.key == key and m.movement_type == "receipt"]
        expiry = min((m.expiry_date for m in receipts if m.expiry_date), default=None)
        first = min((m.occurred_on for m in receipts), default=date.max)
        return expiry, first

    def allocate_invoice_line(self, *, sku: str, quantity: Any, customer_id: str, customer_name: str,
                              invoice_ref: str, invoice_line_ref: str, occurred_on: date,
                              source_system: str, recorded_by: str = "",
                              lot_code: Optional[str] = None) -> AllocationResult:
        """Assign an invoice line to lots. Does not write; returns NEW movements only.

        Idempotent per invoice line: allocations already recorded for the same
        customer + invoice + line + SKU are counted first, so a retried request
        never sells the same cases twice. Only an outstanding remainder (for
        example after an earlier shortfall) is allocated again.
        """
        need = to_qty(quantity)
        sku_key = sku.strip().upper()
        prior = [m for m in self.movements
                 if m.movement_type == "sale_allocation" and m.key[0] == sku_key
                 and m.customer_id == customer_id and m.invoice_ref == invoice_ref
                 and m.invoice_line_ref == invoice_line_ref]
        prior_qty = sum((m.quantity_cases for m in prior), Decimal(0))
        if prior_qty > need:
            raise LotError("this invoice line is already allocated to more cases than requested")
        need -= prior_qty
        if need == 0:
            return AllocationResult([], Decimal(0), prior)
        balances = {k: v for k, v in self.balances(sku).items() if v > 0}
        if lot_code:
            balances = {k: v for k, v in balances.items() if k[1] == lot_code.strip().upper()}
        order = sorted(balances, key=lambda k: (self._lot_meta(k)[0] or date.max, self._lot_meta(k)[1], k[1]))
        out: list[LotMovement] = []
        for key in order:
            if need <= 0:
                break
            take = min(need, balances[key])
            lot = next(m.lot_code for m in self.movements if m.key == key)
            out.append(LotMovement(
                company_id=self.company_id, movement_type="sale_allocation", sku=sku.strip(), lot_code=lot,
                quantity_cases=take, occurred_on=occurred_on, source_system=source_system,
                expiry_date=self._lot_meta(key)[0], customer_id=customer_id, customer_name=customer_name,
                invoice_ref=invoice_ref, invoice_line_ref=invoice_line_ref, recorded_by=recorded_by))
            need -= take
        return AllocationResult(out, need, prior)

    def recall(self, sku: str, lot_code: str) -> RecallReport:
        key = (sku.strip().upper(), lot_code.strip().upper())
        r = RecallReport(sku=sku.strip(), lot_code=lot_code.strip())
        for m in sorted(self.movements, key=lambda m: (m.occurred_on, m.idempotency_key)):
            if m.key != key:
                continue
            {"receipt": r.receipts, "sale_allocation": r.customer_shipments,
             "customer_return": r.returns, "adjustment_out": r.other_outbound}[m.movement_type].append(m)
        return r

    def lots_for_customer(self, customer_id: str) -> list[dict]:
        out: dict[tuple[str, str], Decimal] = {}
        for m in self.movements:
            if m.customer_id == customer_id and m.movement_type == "sale_allocation":
                out[m.key] = out.get(m.key, Decimal(0)) + m.quantity_cases
        return [{"sku": k[0], "lot_code": k[1], "quantity_cases": str(v)} for k, v in sorted(out.items())]

    def lot_ages(self, as_of: date) -> list[dict]:
        """On-hand quantity per lot with days since receipt (for aging flags)."""
        rows = []
        for key, qty in sorted(self.balances().items()):
            if qty <= 0:
                continue
            expiry, first = self._lot_meta(key)
            rows.append({"sku": key[0], "lot_code": key[1], "on_hand_cases": qty,
                         "received_on": None if first == date.max else first,
                         "age_days": None if first == date.max else (as_of - first).days,
                         "expiry_date": expiry})
        return rows


def receipt_movements(company_id: str, *, lines: Iterable[dict], supplier_id: str, supplier_name: str,
                      receipt_ref: str, received_on: date, source_system: str, recorded_by: str = "",
                      shipment_id: str = "", po_number: str = "") -> list[LotMovement]:
    """Turn received lines (sku, lot, good_cases, optional expiry_date) into receipts.

    Damaged/quarantined cases are not saleable and are not recorded as lot stock.
    A line without a lot is refused: traceability must not be guessed.
    """
    out = []
    for line in lines:
        lot = _norm(line.get("lot"))
        if not lot:
            raise LotError(f"SKU {line.get('sku')!r}: a lot/batch code is required for traceability")
        good = Decimal(str(line.get("good_cases", 0)))
        if good <= 0:
            continue
        exp = line.get("expiry_date")
        out.append(LotMovement(
            company_id=company_id, movement_type="receipt", sku=_norm(line.get("sku")), lot_code=lot,
            quantity_cases=to_qty(good), occurred_on=received_on, source_system=source_system,
            expiry_date=date.fromisoformat(str(exp)[:10]) if exp else None, supplier_id=supplier_id,
            supplier_name=supplier_name, shipment_id=shipment_id, po_number=po_number,
            receipt_ref=receipt_ref, recorded_by=recorded_by))
    return out


class LotStoreUnavailable(RuntimeError):
    pass


class SupabaseLotStore:
    """Append-only persistence. Every query carries an explicit company filter."""

    def __init__(self, db: Any):
        self._db = db

    def append(self, movements: list[LotMovement]) -> None:
        if not movements:
            return
        try:
            self._db.table(TABLE).upsert(
                [m.to_row() for m in movements], on_conflict="company_id,idempotency_key",
                ignore_duplicates=True).execute()
        except TypeError as exc:
            raise LotStoreUnavailable("safe insert-or-ignore not supported by client") from exc
        except Exception as exc:  # noqa: BLE001
            # The database trigger (migration 20261221071000) serializes outbound
            # movements per lot and rejects any that would oversell it.
            if "active recall quarantine" in str(exc).lower():
                raise LotBalanceConflict("Active recall quarantine: choose an unaffected lot after review") from exc
            if "insufficient lot balance" in str(exc).lower():
                raise LotBalanceConflict(
                    "another sale used this lot's stock first; reload and try again") from exc
            log.warning("lot ledger write failed (%s)", type(exc).__name__)
            raise LotStoreUnavailable("lot ledger unavailable") from exc

    def load(self, company_id: str) -> LotLedger:
        if not company_id:
            raise LotStoreUnavailable("tenant missing")
        rows_all: list[LotMovement] = []
        offset = 0
        while True:
            try:
                res = (self._db.table(TABLE).select("*").eq("company_id", company_id)
                       .order("recorded_at", desc=False).order("movement_id", desc=False)
                       .range(offset, offset + PAGE_SIZE - 1).execute())
                rows = getattr(res, "data", None)
                if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
                    raise LotStoreUnavailable("invalid page")
                for row in rows:
                    if not isinstance(row, dict) or str(row.get("company_id")) != str(company_id):
                        raise LotStoreUnavailable("inconsistent tenant")
                    rows_all.append(LotMovement.from_row(row))
            except LotStoreUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001 — never return a partial ledger
                raise LotStoreUnavailable("lot ledger unavailable") from exc
            if len(rows) < PAGE_SIZE:
                return LotLedger(company_id, rows_all)
            offset += PAGE_SIZE
            if offset >= MAX_ROWS:
                raise LotStoreUnavailable("lot ledger exceeds safe limit")
