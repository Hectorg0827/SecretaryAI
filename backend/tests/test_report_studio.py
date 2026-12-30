from datetime import datetime, timezone, timedelta, date
from io import BytesIO
import base64
from dataclasses import replace

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from app.reporting.access import ReportAccessDenied, validate_grant
from app.reporting.engine import ReportDefinition, sales_rows, allow, snapshot_rows
from app.reporting.exports import export_report

NOW = datetime(2026, 12, 28, 20, tzinfo=timezone.utc)
USER = {"sub": "u1", "company_id": "c1", "role": "manager"}
COMPANY = {"id": "c1", "qb_type": "online", "qb_connection_status": "connected",
           "qbo_realm_id": "realm", "qbo_connected_at": (NOW-timedelta(days=1)).isoformat()}
ROW = {"id":"g1", "company_id":"c1", "user_id":"u1", "lion_role":"manager", "dataset":"sales",
       "provider":"qbo", "provider_environment":"sandbox", "provider_identity":"realm",
       "connection_stamp":COMPANY["qbo_connected_at"], "scope":"customers", "entity_ids":["allowed"],
       "fields":["customer","net_sales","prior_sales","change","orders"], "currency":"USD",
       "single_currency_verified":True, "verified_at":(NOW-timedelta(hours=1)).isoformat(),
       "expires_at":(NOW+timedelta(hours=1)).isoformat(), "revoked_at":None,
       "evidence_ref":"audit-reference", "verified_by":"independent-verifier"}

def grant(row=None, company=None, user=None, environment="sandbox"):
    return validate_grant(user or USER, company or COMPANY, row or ROW, "sales", now=NOW, environment=environment)

@pytest.mark.parametrize("patch", [
    {"user_id":"other"}, {"company_id":"other"}, {"lion_role":"owner"},
    {"provider_identity":"other"}, {"provider_environment":"production"},
    {"connection_stamp":NOW.isoformat()}, {"revoked_at":NOW.isoformat()},
    {"expires_at":NOW.isoformat()}, {"scope":"company"}, {"entity_ids":[]},
    {"fields":["net_sales","cost"]}, {"single_currency_verified":False},
    {"verified_by":""}, {"expires_at":(NOW+timedelta(days=3)).isoformat()},
])
def test_unverified_grants_denied(patch):
    with pytest.raises(ReportAccessDenied):
        grant({**ROW,**patch})

def test_disconnected_desktop_changed_role_or_environment_denied():
    for company in ({**COMPANY,"qb_connection_status":"disconnected"}, {**COMPANY,"qb_type":"desktop"}):
        with pytest.raises(ReportAccessDenied):
            grant(company=company)
    with pytest.raises(ReportAccessDenied):
        grant(user={**USER,"role":"sales_rep"})
    with pytest.raises(ReportAccessDenied):
        grant(environment="production")

def definition(columns):
    return ReportDefinition(dataset="sales", columns=columns, group_by="customer",
                            start=date(2025,1,1),end=date(2025,1,31))

def test_scoped_sales_totals_do_not_reveal_other_records():
    data = {"quality":{"lines_skipped":0,"invoices_duplicate":0,"invoices_outside_period":0},
            "customers":[{"id":"allowed","name":"Allowed"},{"id":"restricted","name":"SECRET"}],
            "products":[{"id":"p","name":"Product","brand":"Brand"}],"reps":[""],
            "facts":[[0,0,0,0,0,12345,1,0],[0,1,1,0,0,9999999,1,0],[1,2,0,0,0,10000,1,0]]}
    assert sales_rows(data,definition(["customer","net_sales","prior_sales","change","orders"]),grant()) == [
        ["Allowed","123.45","100.00","23.45",1]]
    with pytest.raises(ReportAccessDenied):
        allow(definition(["customer","change"]),replace(grant(),fields=frozenset({"customer","change"})))
    with pytest.raises(ValueError):
        sales_rows({**data,"quality":{}},definition(["customer","net_sales"]),grant())

def test_invalid_definition_and_export_formula_guard():
    with pytest.raises(ValidationError):
        ReportDefinition(dataset="sales",columns=["customer","cost"],group_by="customer",
                         start=date(2025,1,1),end=date(2025,1,31))
    data={"columns":["customer","net_sales"],"rows":[["=1+1","-12.34"]],
          "source":"quickbooks_online","as_of":NOW.isoformat(),"currency":"USD","scope":"customers","accounting_reconciled":False}
    csv=base64.b64decode(export_report(data,"csv")["content_base64"]).decode("utf-8-sig")
    assert "'=1+1,-12.34" in csv
    workbook=load_workbook(BytesIO(base64.b64decode(export_report(data,"xlsx")["content_base64"])))
    assert workbook["Report"]["A2"].data_type == "s"
    assert workbook["Report"]["A2"].value == "=1+1"


def test_verified_overview_filters_before_every_aggregate_and_hides_company_goal():
    from app.reporting.overview import overview_values, confirmed_target, periods
    today = date(2026, 12, 28)
    y, q, qend = periods(today)
    assert (y, q, qend) == (date(2026,1,1), date(2026,10,1), date(2026,12,31))
    data = {"quality":{"lines_skipped":0,"invoices_duplicate":0,"invoices_outside_period":0},
            "customers":[{"id":"allowed","name":"Allowed"},{"id":"restricted","name":"SECRET"}],
            "facts":[[0,0,0,0,0,10000,1,0],[0,1,0,0,0,20000,1,(q-y).days],
                     [0,2,0,0,0,30000,1,(today-y).days],[0,3,1,0,0,99999999,1,(today-y).days],
                     [1,4,0,0,0,40000,1,0],[1,5,1,0,0,99999999,1,0]]}
    out = overview_values(data, grant(), today)
    assert (out["ytd"],out["qtd"],out["mtd"],out["prior_ytd"],out["orders_ytd"]) == ("600.00","500.00","300.00","400.00",3)
    assert out["monthly"][11]["sales"] == "300.00"
    restricted = replace(grant(), fields=frozenset({"net_sales","goal_target"}))
    out2 = overview_values(data, restricted, today)
    assert out2["prior_ytd"] is None and out2["orders_ytd"] is None
    goal = {"company_id":"c1","period_start":y.isoformat(),"deadline":"2026-12-31","metric":"net_sales",
            "goal_type":"sales_target","currency":"USD","status":"active","confirmed_at":"2026-01-01",
            "brands":[],"states":[],"target_value":"1000.00"}
    assert confirmed_target([goal], restricted, y,date(2026,12,31),"600.00")["target"] is None
    whole = replace(restricted,scope="company",entity_ids=frozenset())
    assert confirmed_target([goal], whole, y,date(2026,12,31),"600.00") == {
        "target":"1000.00","remaining":"400.00","attainment_pct":"60.0","status":"confirmed"}
    assert confirmed_target([goal,goal], whole, y,date(2026,12,31),"600.00")["target"] is None


def test_pdf_html_contains_data_only_and_no_external_resources():
    from app.reporting.exports import pdf_html
    raw = pdf_html({"columns":["customer","net_sales"],"rows":[['<img src="https://example.invalid/x">','12.00']],
                    "source":"quickbooks_online","currency":"USD","scope":"customers","as_of":"2026-12-28"})
    assert "&lt;img" in raw and '<img src=' not in raw
    assert "Content-Security-Policy" in raw and "default-src" in raw
    assert "Not reconciled to general ledger" in raw


@pytest.mark.asyncio
async def test_overview_does_not_construct_provider_without_grant(monkeypatch):
    from fastapi import Response, HTTPException
    from app.api import report_studio as route
    async def check(_user):
        return None
    async def deny(*_args):
        raise HTTPException(403, "Denied")
    def unexpected(*_args):
        pytest.fail("Provider initialized before grant")
    monkeypatch.setattr(route,"_check",check)
    monkeypatch.setattr(route,"_grant",deny)
    monkeypatch.setattr(route,"_adapter",unexpected)
    with pytest.raises(HTTPException) as exc:
        await route.overview(Response(), user=USER,db=None)
    assert exc.value.status_code == 403


def ar_grant(**patch):
    fields = ["customer", "open_invoice_balance", "not_due", "overdue_1_30",
              "overdue_31_60", "overdue_61_90", "overdue_91_plus", "unaged"]
    return validate_grant(USER, COMPANY, {**ROW, "dataset": "receivables",
                          "fields": fields, **patch}, "receivables", now=NOW, environment="sandbox")


def ar_invoice(ident, days, amount="10.00", customer="allowed", **patch):
    from types import SimpleNamespace
    from decimal import Decimal
    return SimpleNamespace(**{"qb_id": ident, "customer_id": customer, "customer_name": "Allowed",
                              "date": NOW.date()-timedelta(days=200),
                              "due_date": NOW.date()-timedelta(days=days) if days is not None else None,
                              "balance": Decimal(amount), "currency": "USD", **patch})


def test_open_invoice_aging_boundaries_scoped_before_aggregation():
    from app.reporting.engine import receivables_rows, AGING_BUCKETS
    d = ReportDefinition(dataset="receivables", columns=["customer", "open_invoice_balance", *AGING_BUCKETS])
    invoices = [ar_invoice(str(i), day) for i, day in enumerate([-1,0,1,30,31,60,61,90,91,None])]
    invoices.append(ar_invoice("secret", 91, "999999.99", "restricted", customer_name="SECRET"))
    assert receivables_rows(invoices, d, ar_grant(), NOW.date()) == [
        ["Allowed", "100.00", "20.00", "20.00", "20.00", "20.00", "10.00", "10.00"]]
    assert receivables_rows(invoices[-1:], d, ar_grant(), NOW.date()) == []


def test_open_invoice_aging_rejects_invalid_source_and_permissions():
    from app.reporting.engine import receivables_rows
    d = ReportDefinition(dataset="receivables", columns=["customer","open_invoice_balance"])
    for source in ([ar_invoice("a",1),ar_invoice("a",2)], [ar_invoice("a",1,currency="EUR")],
                   [ar_invoice("a",1,amount="1.001")], [ar_invoice("a",1,amount="0")],
                   [ar_invoice("a",1,date=NOW.date()+timedelta(days=1))],
                   [ar_invoice("a",1,customer_name="")]):
        with pytest.raises(ValueError):
            receivables_rows(source,d,ar_grant(),NOW.date())
    with pytest.raises(ReportAccessDenied):
        ar_grant(single_currency_verified=False)
    with pytest.raises(ReportAccessDenied):
        receivables_rows([],d,ar_grant(fields=["customer","not_due"]),NOW.date())
    with pytest.raises(ValidationError):
        ReportDefinition(dataset="receivables",columns=["open_invoice_balance"])
    with pytest.raises(ValidationError):
        ReportDefinition(dataset="receivables",columns=["customer","not_due"],start=NOW.date())


def test_open_invoice_aging_export_basis():
    from app.reporting.exports import pdf_html
    from app.reporting.engine import envelope
    d = ReportDefinition(dataset="receivables",columns=["customer","open_invoice_balance"])
    result = envelope(d,ar_grant(),[["Allowed","10.00"]])
    result["aging_date"] = NOW.date().isoformat()
    assert "not-ledger-ar" in export_report(result,"csv")["filename"]
    assert "not ledger AR" in pdf_html(result)
    file = export_report(result,"xlsx")
    book = load_workbook(BytesIO(base64.b64decode(file["content_base64"])))
    assert ["basis", "open_invoices_only_not_ledger_ar"] in [list(r) for r in book["Source"].values]


@pytest.mark.asyncio
async def test_receivables_execute_rechecks_grant_after_read(monkeypatch):
    from fastapi import HTTPException
    from app.api import report_studio as route
    class Source:
        async def get_open_invoice_summaries(self):
            return [ar_invoice("a",1)]
    async def check(_user):
        return None
    async def load(*_args):
        return ar_grant()
    async def revoked(*_args):
        raise HTTPException(403,"Revoked")
    monkeypatch.setattr(route,"_check",check)
    monkeypatch.setattr(route,"_grant",load)
    monkeypatch.setattr(route,"_adapter",lambda *_: Source())
    monkeypatch.setattr(route,"_recheck",revoked)
    d = ReportDefinition(dataset="receivables",columns=["customer","open_invoice_balance"])
    with pytest.raises(HTTPException) as exc:
        await route._execute(None, USER, d)
    assert exc.value.status_code == 403


def ap_grant(**patch):
    from app.reporting.engine import AGING_BUCKETS
    return validate_grant(USER, COMPANY, {**ROW, "dataset": "payables",
                          "scope": "vendors", "fields": ["vendor","open_bill_balance",*AGING_BUCKETS],
                          **patch}, "payables", now=NOW, environment="sandbox")


def ap_bill(ident, days, amount="10.00", vendor="allowed", **patch):
    from decimal import Decimal
    return {"qb_id": ident, "vendor_id": vendor, "vendor_name": "Allowed supplier",
            "date": NOW.date()-timedelta(days=200),
            "due_date": NOW.date()-timedelta(days=days) if days is not None else None,
            "balance": Decimal(amount), "currency":"USD", **patch}


def test_payables_scope_and_aging():
    from app.reporting.engine import payables_rows, AGING_BUCKETS
    d = ReportDefinition(dataset="payables",columns=["vendor","open_bill_balance",*AGING_BUCKETS])
    bills = [ap_bill(str(i), day) for i, day in enumerate([-1,0,1,30,31,60,61,90,91,None])]
    bills.append(ap_bill("hidden",91,"999999.99","restricted",vendor_name="SECRET"))
    assert payables_rows(bills,d,ap_grant(),NOW.date()) == [
        ["Allowed supplier","100.00","20.00","20.00","20.00","20.00","10.00","10.00"]]
    assert payables_rows(bills[-1:],d,ap_grant(),NOW.date()) == []
    with pytest.raises(ReportAccessDenied):
        payables_rows(bills,d,ar_grant(),NOW.date())


def test_payables_grant_and_source_fail_closed():
    from app.reporting.engine import payables_rows
    d = ReportDefinition(dataset="payables",columns=["vendor","open_bill_balance"])
    for patch in ({"scope":"customers"},{"scope":"vendors","entity_ids":[]},
                  {"single_currency_verified":False},{"fields":["vendor","net_sales"]},
                  {"user_id":"other"},{"revoked_at":NOW.isoformat()}):
        with pytest.raises(ReportAccessDenied):
            ap_grant(**patch)
    with pytest.raises(ReportAccessDenied):
        payables_rows([],d,ap_grant(fields=["vendor","not_due"]),NOW.date())
    for source in ([ap_bill("a",1),ap_bill("a",2)], [ap_bill("a",1,currency="EUR")],
                   [ap_bill("a",1,amount="1.001")], [ap_bill("a",1,amount="0")],
                   [ap_bill("a",1,vendor_name="")], [ap_bill("a",1,vendor_id=123)],
                   [ap_bill("a",1,date=NOW.date()+timedelta(days=1))]):
        with pytest.raises(ValueError):
            payables_rows(source,d,ap_grant(),NOW.date())
    for cols in (["open_bill_balance"],["vendor"],["customer","open_bill_balance"]):
        with pytest.raises(ValidationError):
            ReportDefinition(dataset="payables",columns=cols)


@pytest.mark.asyncio
async def test_qbo_open_bill_summary_strict_header_source():
    from app.connectors.qb_online import QBOnlineAdapter
    bill = {"Id":"1","VendorRef":{"value":"v1","name":"Supplier"},
            "TxnDate":"2025-01-01","DueDate":"2025-01-31",
            "TotalAmt":"50.00","Balance":"20.00","CurrencyRef":{"value":"USD"},
            "PrivateNote":"SECRET","Line":[{"Description":"SECRET"}]}
    class FakeQuery:
        def __init__(self, rows):
            self.rows = rows
        async def _query_all(self, entity, *, record_limit):
            assert entity == "Bill" and record_limit == 20000
            return self.rows
    source = FakeQuery([bill,{**bill,"Id":"2","Balance":"0.00"}])
    rows = await QBOnlineAdapter.get_open_bill_summaries_read_only(source)
    assert len(rows) == 1 and rows[0]["vendor_id"] == "v1"
    assert rows[0]["due_date"] == date(2025,1,31)
    assert "SECRET" not in str(rows)
    for patch in ({"VendorRef":{"value":123,"name":"Supplier"}},
                  {"CurrencyRef":{"value":"???"}},{"Balance":None},{"TxnDate":"unknown"}):
        with pytest.raises((ValueError,TypeError)):
            await QBOnlineAdapter.get_open_bill_summaries_read_only(FakeQuery([{**bill,**patch}]))


@pytest.mark.asyncio
async def test_payables_execute_rechecks_permission(monkeypatch):
    from fastapi import HTTPException
    from app.api import report_studio as route
    class Source:
        async def get_open_bill_summaries_read_only(self):
            return [ap_bill("a",1,date=date.today()-timedelta(days=10))]
    async def check(_):
        return None
    async def load(*_):
        return ap_grant()
    async def revoked(*_):
        raise HTTPException(403,"Revoked")
    monkeypatch.setattr(route,"_check",check)
    monkeypatch.setattr(route,"_grant",load)
    monkeypatch.setattr(route,"_adapter",lambda *_: Source())
    monkeypatch.setattr(route,"_recheck",revoked)
    d = ReportDefinition(dataset="payables",columns=["vendor","open_bill_balance"])
    with pytest.raises(HTTPException) as exc:
        await route._execute(None,USER,d)
    assert exc.value.status_code == 403


def test_payables_export_basis():
    from app.reporting.engine import envelope
    from app.reporting.exports import pdf_html
    d = ReportDefinition(dataset="payables",columns=["vendor","open_bill_balance"])
    result = envelope(d,ap_grant(),[["Allowed supplier","10.00"]])
    result["aging_date"] = NOW.date().isoformat()
    assert "not-ledger-ap" in export_report(result,"csv")["filename"]
    assert "not ledger AP" in pdf_html(result)
    book = load_workbook(BytesIO(base64.b64decode(export_report(result,"xlsx")["content_base64"])))
    assert ("basis","open_bills_only_not_ledger_ap") in list(book["Source"].values)


def profit_grant(**patch):
    return validate_grant(USER, COMPANY, {**ROW,"dataset":"profitability",
        "fields":["customer","product","brand","rep","product_line_sales","estimated_cost",
                  "estimated_profit","estimated_margin_pct","uncosted_lines"],
        "cost_basis_verified":True, **patch}, "profitability", now=NOW, environment="sandbox")


def profit_definition(group="customer", columns=None):
    return ReportDefinition(dataset="profitability",group_by=group,
        columns=columns or [group,"product_line_sales","estimated_cost","estimated_profit",
                            "estimated_margin_pct","uncosted_lines"],
        start=date(2025,1,1),end=date(2025,1,31))


def profit_doc(ident, customer="allowed", quantity="2", amount="100.00", **patch):
    return {"Id":ident,"CustomerRef":{"value":customer,"name":customer},"TxnDate":"2025-01-10",
            "TotalAmt":amount,"CurrencyRef":{"value":"USD"},"Line":[
            {"Id":"l1","DetailType":"SalesItemLineDetail","Amount":amount,
             "SalesItemLineDetail":{"ItemRef":{"value":"p","name":"Product"},"Qty":quantity}}],**patch}


def profit_source(*invoices, credits=()):
    return {"documents":{"Invoice":list(invoices),"CreditMemo":list(credits),"SalesReceipt":[],"RefundReceipt":[]},
            "items":{"p":{"name":"Product","brand":"Brand","type":"Inventory","cost":"20.00"}},
            "rep_field":"configured"}


def test_profitability_is_scoped_and_exact_with_returns():
    from app.reporting.profitability import profitability_rows
    src = profit_source(profit_doc("1"),profit_doc("secret","restricted",amount="999999.00"),
                        credits=[profit_doc("2",quantity="1",amount="40.00")])
    assert profitability_rows(src,profit_definition(),profit_grant()) == [
        ["allowed","60.00","20.00","40.00","66.67",0]]
    assert profitability_rows(src,profit_definition("brand"),profit_grant()) == [
        ["Brand","60.00","20.00","40.00","66.67",0]]
    assert profitability_rows(src,profit_definition("product"),profit_grant()) == [
        ["Product","60.00","20.00","40.00","66.67",0]]


def test_profitability_missing_cost_is_not_zero_and_negative_sales_no_margin():
    from app.reporting.profitability import profitability_rows
    src = profit_source(profit_doc("1"),profit_doc("2",quantity=None,amount="50.00"))
    assert profitability_rows(src,profit_definition(),profit_grant()) == [
        ["allowed","150.00",None,None,None,1]]
    src = profit_source(credits=[profit_doc("2",quantity="1",amount="40.00")])
    assert profitability_rows(src,profit_definition(),profit_grant()) == [
        ["allowed","-40.00","-20.00","-20.00",None,0]]
    src = profit_source(profit_doc("1"))
    src["items"]["p"]["cost"]="0"
    assert profitability_rows(src,profit_definition(),profit_grant()) == [
        ["allowed","100.00",None,None,None,1]]


def test_profitability_denies_incomplete_or_unverified_input():
    from app.reporting.profitability import profitability_rows
    for patch in ({"cost_basis_verified":False},{"single_currency_verified":False},{"scope":"vendors"}):
        with pytest.raises(ReportAccessDenied):
            profit_grant(**patch)
    with pytest.raises(ReportAccessDenied):
        profitability_rows(profit_source(profit_doc("1")),
          profit_definition(columns=["customer","estimated_margin_pct"]),
          profit_grant(fields=["customer","estimated_margin_pct"]))
    for docs in ([profit_doc("1"),profit_doc("1")],
                 [profit_doc("1",CurrencyRef={"value":"EUR"})],
                 [profit_doc("1",GlobalTaxCalculation="TaxInclusive")],
                 [profit_doc("1",TxnDate="2025-02-01")],
                 [profit_doc("1",Line=[{"DetailType":"Unsupported"}])]):
        with pytest.raises(ValueError):
            profitability_rows(profit_source(*docs),profit_definition(),profit_grant())
    src=profit_source(profit_doc("1"))
    src["rep_field"]="unknown"
    with pytest.raises(ValueError):
        profitability_rows(src,profit_definition("rep"),profit_grant())


def test_profitability_export_preserves_estimate_label():
    from app.reporting.engine import envelope
    from app.reporting.exports import pdf_html
    d=profit_definition()
    result=envelope(d,profit_grant(),[["allowed","100.00","40.00","60.00","60.00",0]])
    assert "estimated-product-line-profit-not-ledger" in export_report(result,"csv")["filename"]
    assert "not ledger COGS" in pdf_html(result)
    book=load_workbook(BytesIO(base64.b64decode(export_report(result,"xlsx")["content_base64"])))
    assert ("basis","product_lines_current_purchase_cost_estimate") in list(book["Source"].values)


@pytest.mark.asyncio
async def test_profitability_revoked_after_source_read(monkeypatch):
    from fastapi import HTTPException
    from app.api import report_studio as route
    class Source:
        async def get_profitability_inputs_read_only(self,*_):
            return profit_source(profit_doc("1"))
    async def check(_):
        return None
    async def grant_load(*_):
        return profit_grant()
    async def revoked(*_):
        raise HTTPException(403,"Revoked")
    monkeypatch.setattr(route,"_check",check)
    monkeypatch.setattr(route,"_grant",grant_load)
    monkeypatch.setattr(route,"_adapter",lambda *_:Source())
    monkeypatch.setattr(route,"_recheck",revoked)
    with pytest.raises(HTTPException) as exc:
        await route._execute(None,USER,profit_definition())
    assert exc.value.status_code == 403


def movement_grant(**patch):
    return validate_grant(USER,COMPANY,{**ROW,"dataset":"inventory_movement","scope":"items",
        "stock_unit_basis_verified":True,"fields":["name","sku","brand","quantity_on_hand","billed_units_30d",
        "cover_days","movement_status","reorder_status","reorder_point"],**patch},
        "inventory_movement",now=NOW,environment="sandbox")


def valuation_grant(**patch):
    return validate_grant(USER,COMPANY,{**ROW,"dataset":"inventory_valuation","scope":"items",
        "cost_basis_verified":True,"fields":["name","brand","supplier","sku","quantity_on_hand",
        "unit_purchase_cost","estimated_stock_value","uncosted_items"],**patch},
        "inventory_valuation",now=NOW,environment="sandbox")


def stock_item(ident="allowed",**patch):
    return {"id":ident,"name":"Product","sku":"P1","brand":"Brand","qty":"10.5","reorder":"12",
            "cost":"2.50","supplier":"Vendor","supplier_id":"v1","active":True,"type":"Inventory",**patch}


def billed_doc(ident="1", item="allowed", qty="21", **patch):
    return {"Id":ident,"TxnDate":"2025-01-10","TotalAmt":"100.00","Line":[
        {"Id":"l1","DetailType":"SalesItemLineDetail","SalesItemLineDetail":{"ItemRef":{"value":item},"Qty":qty}}],
        **patch}


def movement_def():
    return ReportDefinition(dataset="inventory_movement",columns=["name","quantity_on_hand","billed_units_30d",
        "cover_days","movement_status","reorder_status"])


def test_stock_movement_scopes_before_aggregation():
    from app.reporting.inventory import movement_rows
    source={"items":[stock_item(),stock_item("restricted",name="SECRET",qty="90000")],
            "documents":{"Invoice":[billed_doc(),billed_doc("2","restricted","9999")],"SalesReceipt":[]}}
    assert movement_rows(source,movement_def(),movement_grant(),date(2025,1,1),date(2025,1,30)) == [
        ["Product","10.5","21","15.00","Low cover (≤30d)","At or below reorder point"]]
    source["documents"]["Invoice"]=[]
    assert movement_rows(source,movement_def(),movement_grant(),date(2025,1,1),date(2025,1,30))[0][2:5] == [
        "0",None,"No billed units"]


def test_stock_movement_unknown_quantity_and_permission_guards():
    from app.reporting.inventory import movement_rows
    source={"items":[stock_item()],"documents":{"Invoice":[billed_doc(qty=None)],"SalesReceipt":[]}}
    assert movement_rows(source,movement_def(),movement_grant(),date(2025,1,1),date(2025,1,30))[0][2:5] == [
        None,None,"Unknown"]
    with pytest.raises(ReportAccessDenied):
        movement_grant(stock_unit_basis_verified=False)
    with pytest.raises(ReportAccessDenied):
        d=ReportDefinition(dataset="inventory_movement",columns=["name","cover_days"])
        movement_rows(source,d,movement_grant(fields=["name","cover_days"]),date(2025,1,1),date(2025,1,30))
    source["documents"]["Invoice"]=[billed_doc(),billed_doc()]
    with pytest.raises(ValueError):
        movement_rows(source,movement_def(),movement_grant(),date(2025,1,1),date(2025,1,30))


def test_stock_valuation_scoped_and_grouped_no_quantity_sum():
    from app.reporting.inventory import valuation_rows
    d=ReportDefinition(dataset="inventory_valuation",group_by="brand",columns=["brand","estimated_stock_value","uncosted_items"])
    items=[stock_item(),stock_item("restricted",cost="99999",qty="99999")]
    assert valuation_rows(items,d,valuation_grant()) == [["Brand","26.25",0]]
    s=ReportDefinition(dataset="inventory_valuation",group_by="supplier",columns=["supplier","estimated_stock_value"])
    assert valuation_rows(items,s,valuation_grant()) == [["Vendor","26.25"]]
    with pytest.raises(ValidationError):
        ReportDefinition(dataset="inventory_valuation",group_by="brand",columns=["brand","quantity_on_hand"])
    for patch in ({"cost":None},{"cost":"0"},{"qty":"-1"}):
        assert valuation_rows([stock_item(**patch)],d,valuation_grant()) == [["Brand",None,1]]
    with pytest.raises(ReportAccessDenied):
        valuation_grant(cost_basis_verified=False)
    with pytest.raises(ReportAccessDenied):
        valuation_rows(items,d,valuation_grant(fields=["brand","estimated_stock_value","uncosted_items"]))
    with pytest.raises(ReportAccessDenied):
        validate_grant({**USER,"role":"sales_rep"},COMPANY,{**ROW,"lion_role":"sales_rep",
            "dataset":"inventory_valuation","scope":"items","cost_basis_verified":True,
            "fields":["name","quantity_on_hand"]},"inventory_valuation",now=NOW,environment="sandbox")


def test_inventory_estimate_exports_label_basis():
    from app.reporting.engine import envelope
    from app.reporting.exports import pdf_html
    d=ReportDefinition(dataset="inventory_valuation",group_by="name",columns=["name","estimated_stock_value"])
    result=envelope(d,valuation_grant(),[["Product","26.25"]])
    assert "not-ledger" in export_report(result,"csv")["filename"]
    assert "not ledger inventory value" in pdf_html(result)
    assert "Gross billed units, not shipments" in pdf_html(envelope(movement_def(),movement_grant(),[]))


@pytest.mark.asyncio
async def test_stock_valuation_revoked_after_provider_read(monkeypatch):
    from fastapi import HTTPException
    from app.api import report_studio as route
    class Source:
        async def get_inventory_valuation_inputs_read_only(self):
            return [stock_item()]
    async def check(_):
        return None
    async def load(*_):
        return valuation_grant()
    async def revoke(*_):
        raise HTTPException(403,"Revoked")
    monkeypatch.setattr(route,"_check",check)
    monkeypatch.setattr(route,"_grant",load)
    monkeypatch.setattr(route,"_adapter",lambda *_:Source())
    monkeypatch.setattr(route,"_recheck",revoke)
    d=ReportDefinition(dataset="inventory_valuation",group_by="name",columns=["name","estimated_stock_value"])
    with pytest.raises(HTTPException) as exc:
        await route._execute(None,USER,d)
    assert exc.value.status_code == 403
