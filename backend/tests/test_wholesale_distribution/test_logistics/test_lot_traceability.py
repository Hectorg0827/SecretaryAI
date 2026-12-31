"""Lot traceability: supplier → receipt → customer invoice → recall report."""
import csv
import io
from datetime import date
from decimal import Decimal

import pytest

from app.intelligence.wholesale_distribution.logistics.lot_traceability import (
    LotError, LotLedger, LotMovement, LotStoreUnavailable, SupabaseLotStore, receipt_movements,
)

CID = "11111111-1111-4111-8111-111111111111"


def _ledger():
    led = LotLedger(CID)
    for m in receipt_movements(
        CID, lines=[{"sku": "RIOJA-12", "lot": "L-A", "good_cases": 100, "expiry_date": "2028-06-01"},
                    {"sku": "RIOJA-12", "lot": "L-B", "good_cases": "50.5", "expiry_date": "2027-12-01"}],
        supplier_id="sup-1", supplier_name="Bodega Uno", receipt_ref="RCV-1",
        received_on=date(2026, 11, 1), source_system="wms", shipment_id="SHP-1", po_number="PO-1",
    ):
        led.add(m)
    return led


def _sell(led, qty, customer, invoice, line="1", lot=None):
    res = led.allocate_invoice_line(sku="RIOJA-12", quantity=qty, customer_id=customer,
                                    customer_name=customer.title(), invoice_ref=invoice,
                                    invoice_line_ref=line, occurred_on=date(2026, 12, 1),
                                    source_system="erp", lot_code=lot)
    for m in res.movements:
        led.add(m)
    return res


def test_fefo_allocation_uses_earliest_expiry_first_exact_decimal():
    led = _ledger()
    res = _sell(led, 60, "cust-a", "INV-1")
    assert [(m.lot_code, m.quantity_cases) for m in res.movements] == [
        ("L-B", Decimal("50.5000")), ("L-A", Decimal("9.5000"))]
    assert res.unallocated_cases == 0
    assert led.balances()[("RIOJA-12", "L-A")] == Decimal("90.5")


def test_named_lot_and_shortfall_is_reported_not_guessed():
    led = _ledger()
    res = _sell(led, 120, "cust-b", "INV-2", lot="L-A")
    assert sum(m.quantity_cases for m in res.movements) == Decimal(100)
    assert res.unallocated_cases == Decimal(20)
    assert res.to_dict()["fully_traced"] is False


def test_recall_report_lists_customers_and_on_hand():
    led = _ledger()
    _sell(led, 60, "cust-a", "INV-1")
    _sell(led, 10, "cust-c", "INV-3", lot="L-A")
    led.add(LotMovement(company_id=CID, movement_type="customer_return", sku="RIOJA-12", lot_code="L-A",
                        quantity_cases=Decimal(2), occurred_on=date(2026, 12, 5), source_system="erp",
                        customer_id="cust-c", invoice_ref="INV-3"))
    rep = led.recall("rioja-12", "l-a")
    d = rep.to_dict()
    assert d["found"] and d["suppliers"] == ["Bodega Uno"]
    assert d["received_cases"] == "100.0000"
    assert {c["customer_id"]: c["quantity_cases"] for c in d["customers"]} == {
        "cust-c": "8.0000", "cust-a": "9.5000"}
    assert rep.on_hand == Decimal("82.5")
    rows = list(csv.reader(io.StringIO(rep.to_csv())))
    assert rows[0][2] == "movement"
    assert [r[2] for r in rows[1:]] == ["receipt", "sold_to_customer", "sold_to_customer", "customer_return", "on_hand"]
    assert led.lots_for_customer("cust-a") == [
        {"sku": "RIOJA-12", "lot_code": "L-A", "quantity_cases": "9.5000"},
        {"sku": "RIOJA-12", "lot_code": "L-B", "quantity_cases": "50.5000"}]


def test_unknown_lot_recall_is_empty_not_fabricated():
    assert _ledger().recall("RIOJA-12", "NOPE").to_dict()["found"] is False


def test_csv_neutralises_formula_injection():
    led = LotLedger(CID)
    led.add(LotMovement(company_id=CID, movement_type="receipt", sku="X", lot_code="L1",
                        quantity_cases=Decimal(1), occurred_on=date(2026, 1, 1), source_system="wms",
                        supplier_name="=HYPERLINK(\"evil\")", receipt_ref="R"))
    assert "'=HYPERLINK" in led.recall("X", "L1").to_csv()


def test_validation_and_tenant_guards():
    with pytest.raises(LotError):
        receipt_movements(CID, lines=[{"sku": "X", "good_cases": 1}], supplier_id="s", supplier_name="",
                          receipt_ref="R", received_on=date(2026, 1, 1), source_system="wms")
    with pytest.raises(LotError):
        LotMovement(company_id=CID, movement_type="sale_allocation", sku="X", lot_code="L",
                    quantity_cases=Decimal(1), occurred_on=date(2026, 1, 1), source_system="erp")
    with pytest.raises(LotError):
        _ledger().allocate_invoice_line(sku="RIOJA-12", quantity="-1", customer_id="c", customer_name="",
                                        invoice_ref="i", invoice_line_ref="1", occurred_on=date(2026, 1, 1),
                                        source_system="erp")
    other = receipt_movements("22222222-2222-4222-8222-222222222222", lines=[
        {"sku": "X", "lot": "L", "good_cases": 1}], supplier_id="s", supplier_name="", receipt_ref="R",
        received_on=date(2026, 1, 1), source_system="wms")[0]
    with pytest.raises(LotError):
        LotLedger(CID).add(other)


def test_duplicate_movements_are_idempotent():
    led = _ledger()
    again = receipt_movements(CID, lines=[{"sku": "RIOJA-12", "lot": "L-A", "good_cases": 100,
                                           "expiry_date": "2028-06-01"}],
                              supplier_id="sup-1", supplier_name="Bodega Uno", receipt_ref="RCV-1",
                              received_on=date(2026, 11, 1), source_system="wms")
    assert led.add(again[0]) is False


# ── Store ────────────────────────────────────────────────────────────────────

class _Res:
    def __init__(self, data):
        self.data = data


class _Q:
    def __init__(self, db):
        self.db, self.filters, self.rng = db, {}, (0, 0)

    def upsert(self, rows, on_conflict, ignore_duplicates):
        assert on_conflict == "company_id,idempotency_key" and ignore_duplicates is True
        self.db.rows.extend(rows)
        return self

    def select(self, *_):
        return self

    def eq(self, k, v):
        self.filters[k] = v
        return self

    def order(self, *_a, **_k):
        return self

    def range(self, a, b):
        self.rng = (a, b)
        return self

    def execute(self):
        if self.db.leak:
            return _Res(self.db.rows)
        rows = [r for r in self.db.rows if r["company_id"] == self.filters.get("company_id", r["company_id"])]
        return _Res(rows[self.rng[0]:self.rng[1] + 1])


class _DB:
    def __init__(self, leak=False):
        self.rows, self.leak = [], leak

    def table(self, name):
        assert name == "inventory_lot_movements"
        return _Q(self)


def test_store_round_trip_and_tenant_check():
    db = _DB()
    store = SupabaseLotStore(db)
    store.append(_ledger().movements)
    led = store.load(CID)
    assert led.balances()[("RIOJA-12", "L-B")] == Decimal("50.5")
    db.rows.append(dict(db.rows[0], company_id="22222222-2222-4222-8222-222222222222", idempotency_key="z"))
    assert len(store.load(CID).movements) == 2
    db.leak = True
    with pytest.raises(LotStoreUnavailable):
        store.load(CID)


def test_retried_invoice_line_is_not_allocated_twice():
    """Review 5010028889: same invoice line twice must not sell lot A then lot B."""
    led = LotLedger(CID, receipt_movements(
        CID, lines=[{"sku": "X", "lot": "A", "good_cases": 10, "expiry_date": "2027-01-01"},
                    {"sku": "X", "lot": "B", "good_cases": 10, "expiry_date": "2028-01-01"}],
        supplier_id="s", supplier_name="", receipt_ref="R", received_on=date(2026, 1, 1),
        source_system="wms"))
    kw = dict(sku="X", quantity=10, customer_id="c1", customer_name="", invoice_ref="INV-1",
              invoice_line_ref="1", occurred_on=date(2026, 2, 1), source_system="erp")
    first = led.allocate_invoice_line(**kw)
    for m in first.movements:
        led.add(m)
    retry = led.allocate_invoice_line(**kw)
    assert retry.movements == []
    assert retry.unallocated_cases == 0
    assert [m.lot_code for m in retry.already_recorded] == ["A"]
    assert retry.to_dict()["newly_recorded"] == 0 and retry.to_dict()["fully_traced"] is True
    assert led.balances()[("X", "B")] == Decimal(10)


def test_retry_after_shortfall_allocates_only_outstanding_quantity():
    led = _ledger()  # 150.5 cases across two lots
    first = _sell(led, 160, "cust-a", "INV-7")
    assert first.unallocated_cases == Decimal("9.5")
    led.add(LotMovement(company_id=CID, movement_type="receipt", sku="RIOJA-12", lot_code="L-C",
                        quantity_cases=Decimal(50), occurred_on=date(2026, 12, 2), source_system="wms",
                        supplier_id="sup-1", receipt_ref="RCV-2"))
    again = _sell(led, 160, "cust-a", "INV-7")
    assert [(m.lot_code, m.quantity_cases) for m in again.movements] == [("L-C", Decimal("9.5000"))]
    assert again.unallocated_cases == 0
    with pytest.raises(LotError):
        led.allocate_invoice_line(sku="RIOJA-12", quantity=5, customer_id="cust-a", customer_name="",
                                  invoice_ref="INV-7", invoice_line_ref="1", occurred_on=date(2026, 12, 1),
                                  source_system="erp")


def test_database_oversell_rejection_becomes_balance_conflict():
    from app.intelligence.wholesale_distribution.logistics.lot_traceability import LotBalanceConflict

    class Boom:
        def table(self, _):
            return self

        def upsert(self, *a, **k):
            return self

        def execute(self):
            raise RuntimeError('insufficient lot balance for X lot A (available 2, requested 8)')

    with pytest.raises(LotBalanceConflict):
        SupabaseLotStore(Boom()).append(_ledger().movements)
