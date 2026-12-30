"""HTTP acceptance for Report Studio. Only external data, Redis and provider I/O are faked."""
import base64
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO, StringIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.api import report_studio as route
from app.config import Settings
from pydantic import ValidationError
from app.auth import jwt
from app.connectors.qb_online import QBOnlineAdapter
from app.reporting.exports import pdf_html
from app.middleware import active_session_boundary as sessions
from app.middleware import department_role_boundary as dept
from app.middleware import finance_role_boundary as finance
from app.middleware.report_only_boundary import ReportOnlyBoundaryMiddleware

ROOT = "/api/report-studio"
A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"


class Query:
    """Minimal in-memory repository, including row filters for all write operations."""
    def __init__(self, rows):
        self.rows, self.filters, self.op, self.size = rows, [], "select", 10000

    def select(self, fields):
        self.fields = fields.split(",")
        return self

    def eq(self, key, val):
        return self.in_(key, [val])

    def in_(self, key, values):
        self.filters.append((key, values))
        return self

    def limit(self, n):
        self.size = n
        return self

    def order(self, *args, **kwargs):
        return self

    def insert(self, values):
        self.op, self.values = "insert", values
        return self

    def update(self, values):
        self.op, self.values = "update", values
        return self

    def delete(self):
        self.op = "delete"
        return self

    def execute(self):
        found = [row for row in self.rows if all(row.get(k) in vals for k, vals in self.filters)][:self.size]
        if self.op == "insert":
            found = [{"id": str(uuid4()), **self.values}]
            self.rows.extend(found)
        elif self.op == "update":
            for row in found:
                row.update(self.values)
        elif self.op == "delete":
            for row in found:
                self.rows.remove(row)
        else:
            found = [{k: r.get(k) for k in self.fields} for r in found]
        return SimpleNamespace(data=found)


class ReportHTTP(TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.stamp = (self.now - timedelta(hours=2)).isoformat()
        self.tables = dict(users=[], companies=[], report_source_grants=[],
                           personal_report_definitions=[], owner_goals=[])
        self.db = SimpleNamespace(table=lambda name: Query(self.tables[name]))
        self.revoked, self.reads = set(), []
        self.after_read = lambda: None
        self.customers = [("c1", "North", "125.25"), ("c2", "South", "870.50")]
        for company in (A, B):
            self.tables["companies"].append(dict(id=company, qb_type="online", qb_connection_status="connected",
                qbo_realm_id="realm-"+company, qbo_connected_at=self.stamp))
        self.settings = SimpleNamespace(secret_key=uuid4().hex, intuit_environment="sandbox", secretaryai_deployment_env="staging",
            secretaryai_report_only_acceptance_enabled=False, secretaryai_report_cutover_company_ids=A+","+B)
        for module in (dept, finance, sessions, route, __import__("app.config", fromlist=["get_settings"])):
            self.replace(module, "get_settings", lambda: self.settings)
        self.replace(sessions, "get_db", lambda: self.db)
        for module in (sessions, jwt):
            self.replace(module, "is_token_revoked", lambda jti, *args: jti in self.revoked)
        self.replace(route, "_adapter", self.adapter)
        app = FastAPI()
        app.dependency_overrides[route.get_db] = lambda: self.db
        app.include_router(route.router, prefix=ROOT)
        app.add_middleware(sessions.ActiveSessionBoundaryMiddleware)
        app.add_middleware(ReportOnlyBoundaryMiddleware, company_ids=A+","+B)
        app.add_middleware(finance.FinanceRoleBoundaryMiddleware)
        app.add_middleware(dept.DepartmentRoleBoundaryMiddleware)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.day = date.today().isoformat()
        self.definition = dict(dataset="sales", columns=["customer", "net_sales"], group_by="customer",
                               start=self.day, end=self.day, chart="table")

    def replace(self, module, attr, value):
        change = patch.object(module, attr, value)
        change.start()
        self.addCleanup(change.stop)

    def session(self, role="manager", company=A, scope="access"):
        uid, jti = str(uuid4()), str(uuid4())
        user = dict(id=uid, company_id=company, role=role, is_active=True, hashed_password="synthetic-password-state")
        self.tables["users"].append(user)
        token = jwt.create_access_token(dict(sub=uid, company_id=company, role=role, scope=scope, jti=jti,
            pwd=jwt.password_session_version(uid, user["hashed_password"])))
        return SimpleNamespace(row=user, jti=jti, headers={"Authorization": "Bearer "+token})

    def grant(self, user, *, dataset="sales", fields=("customer", "net_sales"), entity="c1", **extra):
        cid = user.row["company_id"]
        record = dict(id=str(uuid4()), company_id=cid, user_id=user.row["id"], lion_role=user.row["role"],
            dataset=dataset, provider="qbo", provider_environment="sandbox", provider_identity="realm-"+cid,
            connection_stamp=self.stamp, scope="customers" if entity else "company", entity_ids=[entity] if entity else [],
            fields=list(fields), currency="USD", single_currency_verified=True, verified_by="fixture-operator",
            evidence_ref="fixture-proof", verified_at=(self.now-timedelta(minutes=1)).isoformat(),
            expires_at=(self.now+timedelta(hours=1)).isoformat(), revoked_at=None)
        record.update(extra)
        self.tables["report_source_grants"].append(record)
        return record

    def adapter(self, db, grant):
        self.reads.append((grant.company_id, grant.user_id, grant.dataset))
        return self

    async def get_sales_report_inputs(self, current, prior):
        docs = [dict(id=str(i+1), customer_id=cid, customer_name=label, date=current[1], total=Decimal(amount),
                     currency="USD", line_items=[dict(item_id="item", quantity=1, amount=Decimal(amount))])
                for i,(cid,label,amount) in enumerate(self.customers)]
        self.after_read()
        return dict(current_invoices=docs, prior_invoices=[], current_credits=[], prior_credits=[],
                    current_receipts=[], prior_receipts=[], items={}, rep_field="configured")

    async def get_inventory_qb(self):
        return [SimpleNamespace(qb_id="p1", name="Crate", quantity_on_hand=Decimal(12)),
                SimpleNamespace(qb_id="p2", name="Excluded", quantity_on_hand=Decimal(777))]

    def preview(self, user, **edits):
        return self.client.post(ROOT+"/preview", headers=user.headers, json={**self.definition, **edits})

    def export(self, user, fmt):
        return self.client.post(ROOT+"/export", headers=user.headers,
                                json={"definition": self.definition, "format": fmt})

    def test_shared_definition_recipient_scope_and_downloads(self):
        sender, recipient, blocked = self.session("owner"), self.session(), self.session()
        self.grant(sender, entity=None)
        self.grant(recipient, entity="c2")
        self.assertEqual(len(self.preview(sender).json()["rows"]), 2)
        response = self.preview(recipient)
        self.assertEqual(response.json()["rows"], [["South","870.50"]])
        self.assertEqual(response.headers["cache-control"], "no-store")
        for fmt in ("csv","xlsx"):
            result = self.export(recipient, fmt)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.headers["cache-control"], "no-store")
            raw = base64.b64decode(result.json()["content_base64"])
            if fmt == "csv":
                rows = list(csv.reader(StringIO(raw.decode("utf-8-sig"))))
            else:
                rows = [list(row) for row in load_workbook(BytesIO(raw))["Report"].values]
            self.assertEqual(rows, [self.definition["columns"], ["South","870.50"]])
        before = len(self.reads)
        self.assertEqual(self.preview(blocked).status_code, 403)
        for fmt in ("csv","xlsx","pdf"):
            self.assertEqual(self.export(blocked, fmt).status_code, 403)
        self.assertEqual(len(self.reads), before)

    def test_department_roles_and_legacy_routes(self):
        for role in ("warehouse","viewer","ar_specialist","sales_rep","accounting"):
            user = self.session(role)
            self.grant(user)
            self.assertEqual(self.preview(user).status_code, 403)
            self.assertEqual(self.client.get(ROOT+"/overview", headers=user.headers).status_code, 403)
            self.assertEqual(self.client.get(ROOT+"/catalog", headers=user.headers).json()["datasets"], [])
        self.assertFalse(self.reads)
        worker = self.session("warehouse")
        self.grant(worker, dataset="inventory", fields=["name","quantity_on_hand"], scope="items", entity="p1")
        data = self.client.post(ROOT+"/preview", headers=worker.headers,
            json=dict(dataset="inventory", columns=["name","quantity_on_hand"]))
        self.assertEqual(data.json()["rows"], [["Crate","12"]])
        access = self.client.post(ROOT+"/access-status", headers=worker.headers, json={"dataset":"inventory"})
        self.assertEqual(access.json(), data.json()["access"])
        self.assertEqual(self.client.post(ROOT+"/access-status", headers=worker.headers,
                                          json={"dataset":"sales"}).status_code, 403)
        for user in (worker, self.session("owner")):
            for method, path in [("GET","/api/dashboard/summary"),("POST","/api/chat/message"),
                                 ("GET","/api/insights/sales-report"),("GET","/api/finance/workspace")]:
                self.assertEqual(self.client.request(method,path,headers=user.headers).status_code,403)

    def test_saved_report_mutations_are_personal(self):
        owner, peer, other = self.session(), self.session(), self.session(company=B)
        for user in (owner,peer,other):
            self.grant(user)
        body = {"name":"Personal view", "definition":self.definition}
        post = self.client.post(ROOT+"/saved", headers=owner.headers, json=body)
        self.assertEqual(post.status_code,201)
        path = ROOT+"/saved/"+post.json()["id"]
        for user in (peer,other):
            self.assertEqual(self.client.get(ROOT+"/saved", headers=user.headers).json()["reports"],[])
            self.assertEqual(self.client.put(path, headers=user.headers,json=body).status_code,404)
            self.assertEqual(self.client.delete(path,headers=user.headers).status_code,404)
        self.assertEqual(self.client.put(path,headers=owner.headers,json={**body,"name":"Updated"}).status_code,200)
        self.assertEqual(self.client.get(ROOT+"/saved",headers=owner.headers).json()["reports"][0]["name"],"Updated")
        self.assertEqual(self.client.delete(path,headers=owner.headers).status_code,200)
        self.assertFalse(self.reads)

    def test_revoked_session_and_stale_user(self):
        user = self.session()
        self.grant(user)
        self.revoked.add(user.jti)
        self.assertEqual(self.preview(user).status_code,401)
        self.revoked.clear()
        user.row["is_active"] = False
        self.assertEqual(self.preview(user).status_code,403)
        user.row.update(is_active=True, role="viewer")
        self.assertEqual(self.preview(user).status_code,403)
        user.row.update(role="manager", hashed_password="different-state")
        self.assertEqual(self.preview(user).status_code,401)
        self.assertEqual(self.preview(self.session(scope="connector")).status_code,401)
        self.assertFalse(self.reads)

    def test_permission_revocation_during_read_and_download(self):
        user = self.session()
        grant = self.grant(user)
        self.after_read = lambda: grant.update(revoked_at=self.stamp)
        self.assertEqual(self.preview(user).status_code,403)
        grant.update(revoked_at=None)
        self.after_read = lambda: None
        original = route.export_report
        def render(result, kind):
            download = original(result,kind)
            grant.update(revoked_at=self.stamp)
            return download
        self.replace(route, "export_report", render)
        for fmt in ("csv", "xlsx"):
            grant.update(revoked_at=None)
            response = self.export(user, fmt)
            self.assertEqual(response.status_code, 403)
            self.assertNotIn("content_base64", response.text)

    def test_role_grants_field_scope_expiration_and_realm(self):
        user = self.session()
        grant = self.grant(user)
        self.assertEqual(self.preview(user, columns=["customer","orders"]).status_code,403)
        grant["expires_at"] = self.now.isoformat()
        self.assertEqual(self.preview(user).status_code,403)
        grant["expires_at"] = (self.now+timedelta(hours=1)).isoformat()
        self.tables["companies"][1]["qbo_realm_id"] = grant["provider_identity"]
        self.assertEqual(self.preview(user).status_code,403)
        self.assertFalse(self.reads)

    def test_goals_and_chart_follow_customer_scope(self):
        user = self.session()
        g = self.grant(user,fields=["net_sales","goal_target"])
        today = date.today()
        ystart, qstart, qend = route.periods(today)
        for start,end,value in ((ystart,date(today.year,12,31),"1000.00"),(qstart,qend,"1200.00")):
            self.tables["owner_goals"].append(dict(company_id=A,period_start=start.isoformat(),deadline=end.isoformat(),
                metric="net_sales",goal_type="sales_target",currency="USD",status="active",confirmed_at=self.stamp,
                brands=[],states=[],target_value=value))
        scoped = self.client.get(ROOT+"/overview", headers=user.headers).json()
        self.assertEqual(scoped["ytd"],"125.25")
        self.assertEqual(scoped["monthly"][-1]["sales"],"125.25")
        self.assertIsNone(scoped["goals"]["ytd"]["target"])
        self.assertIsNone(scoped["orders_ytd"])
        g.update(scope="company",entity_ids=[])
        whole = self.client.get(ROOT+"/overview", headers=user.headers).json()
        self.assertEqual(whole["ytd"],"995.75")
        self.assertEqual(whole["goals"]["ytd"]["remaining"],"4.25")
        self.assertEqual(whole["goals"]["qtd"]["remaining"],"204.25")

    def test_scope_applied_to_exact_source_ids_before_display_cleanup(self):
        user = self.session()
        self.grant(user)
        self.customers.append((" c1 ", "Separate source ID", "44.00"))
        self.assertEqual(self.preview(user).json()["rows"], [["North","125.25"]])
        self.assertEqual(self.client.get(ROOT+"/overview",headers=user.headers).json()["ytd"],"125.25")
        raw = base64.b64decode(self.export(user,"csv").json()["content_base64"])
        self.assertEqual(list(csv.reader(StringIO(raw.decode("utf-8-sig"))))[1:], [["North","125.25"]])

    def test_different_customer_labels_never_enter_visible_facts(self):
        user = self.session()
        self.grant(user, entity="x"*64)
        self.customers = [("x"*65, "Out of scope", "100.00"), ("x"*64, "Visible", "9.15")]
        self.assertEqual(self.preview(user).json()["rows"], [["Visible","9.15"]])
        self.customers = [("x"*65, "Out of scope", "100.00")]
        self.assertEqual(self.preview(user).json()["rows"], [])

    def test_pdf_render_boundary_rechecks_before_delivery(self):
        user = self.session()
        grant = self.grant(user)
        async def render(result):
            self.assertEqual(result["rows"], [["North","125.25"]])
            html = pdf_html(result)
            self.assertIn("North", html)
            self.assertNotIn("South", html)
            grant.update(revoked_at=self.stamp)
            return {"content_base64": "fixture"}
        self.replace(route, "export_pdf", render)
        response = self.export(user,"pdf")
        self.assertEqual(response.status_code,403)
        self.assertNotIn("content_base64",response.text)

    def test_saved_reports_recheck_grant_before_delivery(self):
        user = self.session()
        grant = self.grant(user)
        for i in range(100):
            self.tables["personal_report_definitions"].append(dict(
                id=str(uuid4()), company_id=A, user_id=user.row["id"], name=f"Private {i}",
                definition=self.definition))
        with patch.object(route, "load_grant", wraps=route.load_grant) as lookup:
            response = self.client.get(ROOT+"/saved", headers=user.headers)
            self.assertEqual(len(response.json()["reports"]), 100)
            self.assertEqual(lookup.call_count, 1)

        original = route.allow
        def revoke(definition, access):
            original(definition, access)
            grant.update(revoked_at=self.stamp)

        self.replace(route, "allow", revoke)
        response = self.client.get(ROOT+"/saved", headers=user.headers)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("Private", response.text)
        self.assertEqual(self.client.get(ROOT+"/saved", headers=user.headers).json(), {"reports": []})
        self.assertFalse(self.reads)

    def test_scoped_receipts_credits_refunds_and_prior_year_currency(self):
        user = self.session()
        self.grant(user, fields=["customer", "net_sales", "prior_sales"])
        connector = QBOnlineAdapter("fixture", "fixture", "fixture", "fixture", "fixture")
        foreign = set()
        currency = "CAD"

        async def query(entity, clause):
            amounts = {"SalesReceipt": "60", "CreditMemo": "10", "RefundReceipt": "5"}
            day = clause.split("'")[1]
            return [dict(Id=entity+str(i), TxnDate=day, TotalAmt=amounts[entity],
                         CustomerRef=dict(value=cid, name=name),
                         CurrencyRef=dict(value=currency if i or (day, entity) in foreign else "USD"))
                    for i, (cid, name) in enumerate([("c1", "North"), (" c1 ", "Other")])]

        async def inputs(current, prior):
            result = dict(items={}, rep_field="configured")
            for prefix, period in (("current", current), ("prior", prior)):
                result[prefix+"_invoices"] = []
                result[prefix+"_receipts"] = await connector.get_sales_receipts_read_only(*period)
                result[prefix+"_credits"] = await connector.get_sales_credits_read_only(*period)
            return result

        self.replace(connector, "_query_all", query)
        self.replace(self, "get_sales_report_inputs", inputs)
        response = self.preview(user, columns=["customer", "net_sales", "prior_sales"])
        self.assertEqual(response.json()["rows"], [["North", "45.00", "45.00"]])
        prior_day = route.prior_period(date.today(), date.today())[0].isoformat()
        for day in (self.day, prior_day):
            for kind in ("SalesReceipt", "CreditMemo", "RefundReceipt"):
                foreign.clear()
                foreign.add((day, kind))
                with self.subTest(day=day, kind=kind):
                    self.assertEqual(self.preview(user).status_code, 503)
                    download = self.export(user, "csv")
                    self.assertEqual(download.status_code, 503)
                    self.assertNotIn("content_base64", download.text)
        currency = ""
        self.assertEqual(self.preview(user).status_code, 503)

    def test_display_checks_track_scope_without_reading_quickbooks(self):
        user = self.session()
        grant = self.grant(user, fields=["product", "net_sales", "customer"])
        overview = self.client.get(ROOT+"/overview", headers=user.headers).json()
        self.assertEqual(overview["as_of_date"], self.day)
        self.assertEqual(overview["sales_dimension"], "customer")
        access = overview["access"]
        self.assertEqual(set(access), {"revision", "dataset", "ttl_ms"})
        self.assertEqual(access["ttl_ms"], 40000)
        self.assertEqual(self.preview(user).json()["access"], access)
        self.reads.clear()

        def status(**extra):
            return self.client.post(ROOT+"/access-status", headers=user.headers,
                                    json={"dataset": "sales", **extra})

        grant["fields"].reverse()
        fresh = status()
        self.assertEqual(fresh.headers["cache-control"], "no-store")
        self.assertEqual(fresh.json(), access)
        self.assertEqual(status(company_id=B).status_code, 422)
        self.assertEqual(status(dataset="unsupported").status_code, 403)
        grant["entity_ids"] = ["c2"]
        self.assertNotEqual(status().json()["revision"], access["revision"])
        grant.update(entity_ids=["c1"], fields=["net_sales"])
        self.assertNotEqual(status().json()["revision"], access["revision"])
        grant.update(expires_at=(datetime.now(timezone.utc)+timedelta(seconds=10)).isoformat())
        self.assertTrue(0 < status().json()["ttl_ms"] <= 10000)
        grant.update(revoked_at=self.stamp)
        self.assertEqual(status().status_code, 403)
        grant.update(revoked_at=None)
        self.revoked.add(user.jti)
        self.assertEqual(status().status_code, 401)
        self.assertFalse(self.reads)

    def test_summary_only_grant_cannot_open_customer_details(self):
        user = self.session()
        self.grant(user, fields=["net_sales"])
        response = self.client.get(ROOT+"/overview", headers=user.headers).json()
        self.assertIsNone(response["sales_dimension"])
        self.assertIsNone(response["prior_ytd"])
        self.assertEqual(self.preview(user).status_code, 403)


class ReportingIsolation(TestCase):
    def test_rejects_production_database_in_both_sandbox_modes(self):
        def settings_for(ref, mode):
            return Settings(
                _env_file=None, secret_key=uuid4().hex, supabase_url=f"https://{ref}.supabase.co",
                supabase_anon_key="fixture", supabase_service_role_key="fixture",
                database_url=f"postgresql://test@db.{ref}.supabase.co:5432/postgres",
                anthropic_api_key="fixture", intuit_environment="sandbox",
                secretaryai_deployment_env="staging", secretaryai_expected_supabase_project_ref=ref,
                secretaryai_report_cutover_company_ids=A if mode == "tenant" else "",
                secretaryai_report_only_acceptance_enabled=mode == "global",
                secretaryai_push_delivery_enabled=False, secretaryai_invite_delivery_enabled=False,
                secretaryai_email_delivery_mode="disabled", secretaryai_live_email_delivery_approved=False,
                secretaryai_staging_email_pilot_enabled=False, secretaryai_restricted_registrar_enabled=False,
                secretaryai_ar_payment_preview_enabled=False, secretaryai_enforce_runtime_db_role_audit=False,
                billing_enabled=False, computer_use_enabled=False,
            )

        for mode in ("global", "tenant"):
            with self.subTest(mode=mode):
                self.assertEqual(settings_for("a"*20, mode).secretaryai_deployment_env, "staging")
                with self.assertRaisesRegex(ValidationError, "Report-only acceptance requires"):
                    settings_for("fbozcejrrfgnufstadli", mode)

    def test_standard_production_app_uses_verified_reports_and_retires_broad_reads(self):
        from app.reporting.cutover import report_access_mode

        settings = SimpleNamespace(secretaryai_deployment_env="production")
        self.assertEqual(report_access_mode(settings, A), "verified_reports")
        settings.secretaryai_deployment_env = "staging"
        self.assertEqual(report_access_mode(settings, A), "standard")
        settings.secretaryai_report_cutover_company_ids = A
        self.assertEqual(report_access_mode(settings, A), "verified_reports_only")
        app = FastAPI()
        app.add_middleware(ReportOnlyBoundaryMiddleware, verified_reports=True)

        @app.get("/{path:path}")
        def existing(path: str):
            return {"route": path}

        with TestClient(app) as client:
            for slug in ("sales-report", "receivables"):
                for suffix in ("", "/", "?company=other"):
                    response = client.get("/api/insights/"+slug+suffix)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.headers["cache-control"], "no-store")
            for path in ("/api/report-studio/catalog", "/api/report-studio/overview",
                         "/api/insights/price-book", "/auth/me", "/api/settings/modules"):
                self.assertEqual(client.get(path).status_code, 200)
