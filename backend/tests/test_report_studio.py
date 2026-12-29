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
