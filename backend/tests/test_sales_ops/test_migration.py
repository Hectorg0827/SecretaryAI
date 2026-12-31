"""Static guard: every sales-ops table is tenant-isolated and server-only."""
from __future__ import annotations

import re
from pathlib import Path

SQL = (Path(__file__).resolve().parents[2] / "supabase" / "migrations" / "20261221080000_sales_ops.sql").read_text()
TABLES = ["sales_contests", "sales_contest_payouts", "order_queue", "customer_licenses",
          "delivery_plans", "sales_return_records"]


def test_every_table_has_company_id_rls_and_policy():
    created = re.findall(r"CREATE TABLE IF NOT EXISTS public\.([a-z_]+)", SQL)
    assert sorted(created) == sorted(TABLES)
    for table in TABLES:
        body = SQL.split(f"CREATE TABLE IF NOT EXISTS public.{table} (", 1)[1].split(");", 1)[0]
        assert re.search(r"company_id\s+uuid\s+NOT NULL REFERENCES public\.companies", body)
        assert f"ALTER TABLE public.{table}" in SQL and "ENABLE ROW LEVEL SECURITY" in SQL
        assert re.search(rf"CREATE POLICY company_isolation ON public\.{table} FOR ALL TO authenticated\s+"
                         r"USING \(company_id = \(auth\.jwt\(\) ->> 'company_id'\)::uuid\)\s+"
                         r"WITH CHECK", SQL)


def test_no_client_grants_no_truncate_no_delete():
    assert "FROM PUBLIC, anon, authenticated, service_role" in SQL
    grants = re.findall(r"GRANT ([A-Z, ]+) ON", SQL)
    assert grants == ["SELECT, INSERT, UPDATE"]
    assert "TRUNCATE" not in SQL.upper().replace("NO TRUNCATE", "")
    assert not re.search(r"GRANT[^;]*TO (anon|authenticated|PUBLIC)", SQL)


def test_payout_dual_control_constraint():
    assert "approved_by <> requested_by" in SQL
    assert "REFERENCES public.sales_contests(company_id, id)" in SQL

