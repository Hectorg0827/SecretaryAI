"""Disposable localhost PostgreSQL ONLY: concurrent sales cannot oversell a lot.

Two connections, each inside its own transaction, both read the same 10-case
lot as available and then insert an 8-case sale. Without the per-lot lock in
migration 20261221071000 both would commit (16 cases sold from 10). With it,
the second insert waits for the first transaction, re-reads the balance and is
rejected with "insufficient lot balance".

Applies the migration, runs, then removes the objects it created.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "backend/supabase/migrations/20261221071000_import_inventory_traceability.sql"
CID = "11111111-1111-4111-8111-111111117201"
SALE = """INSERT INTO public.inventory_lot_movements
  (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, customer_id, invoice_ref,
   source_system, idempotency_key)
  VALUES ($1, 'sale_allocation', 'RIOJA', 'L1', 8, '2026-12-22', $2, $3, 'erp', $4)"""


async def check() -> None:
    if (
        os.environ.get("SECRETARYAI_TEST_DATABASE_ONLY") != "1"
        or os.environ.get("PGHOST") not in ("localhost", "127.0.0.1")
        or os.environ.get("PGDATABASE") != "sai"
    ):
        raise RuntimeError("Only disposable localhost PostgreSQL is permitted")
    dsn = (f"postgresql://{os.environ.get('PGUSER', 'postgres')}:{os.environ['PGPASSWORD']}"
           f"@{os.environ['PGHOST']}:{os.environ.get('PGPORT', '5432')}/sai")
    admin = await asyncpg.connect(dsn, statement_cache_size=0)
    a = b = None
    created = not await admin.fetchval("SELECT to_regclass('public.inventory_lot_movements') IS NOT NULL")
    try:
        if created:
            await admin.execute(MIGRATION.read_text())
        await admin.execute("INSERT INTO public.companies (id, name) VALUES ($1, 'ci-lot-race')", CID)
        await admin.execute(
            """INSERT INTO public.inventory_lot_movements
               (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, supplier_name,
                receipt_ref, source_system, idempotency_key)
               VALUES ($1, 'receipt', 'RIOJA', 'L1', 10, '2026-12-01', 'Bodega', 'RCV-1', 'wms', 'race-r')""",
            CID)
        a = await asyncpg.connect(dsn, statement_cache_size=0)
        b = await asyncpg.connect(dsn, statement_cache_size=0)
        ta, tb = a.transaction(), b.transaction()
        await ta.start()
        await tb.start()
        await a.execute(SALE, CID, "cust-a", "INV-A", "race-a")      # holds the lot lock
        second = asyncio.create_task(b.execute(SALE, CID, "cust-b", "INV-B", "race-b"))
        await asyncio.sleep(0.5)
        assert not second.done(), "second sale did not wait for the lot lock"
        await ta.commit()
        try:
            await second
        except asyncpg.CheckViolationError as exc:
            assert "insufficient lot balance" in str(exc)
            await tb.rollback()
        else:
            await tb.rollback()
            raise AssertionError("concurrent sale oversold the lot")
        sold = await admin.fetchval(
            "SELECT sum(quantity_cases) FROM public.inventory_lot_movements "
            "WHERE company_id=$1 AND movement_type='sale_allocation'", CID)
        assert sold == 8, sold
        print("PASS concurrent_lot_allocation_cannot_oversell")
    finally:
        for conn in (a, b):
            if conn is not None:
                await conn.close()
        if created:
            await admin.execute(
                "DROP TABLE IF EXISTS public.inventory_lot_movements, public.sku_supply_profiles, "
                "public.vessel_tracking_subscriptions")
            await admin.execute("DROP FUNCTION IF EXISTS public.reject_inventory_lot_movement_rewrite(), "
                                "public.guard_inventory_lot_balance()")
            # The append-only ledger keeps its rows otherwise, so the company
            # (RESTRICT) can only be removed once its tables are gone.
            await admin.execute("DELETE FROM public.companies WHERE id=$1", CID)
        await admin.close()


if __name__ == "__main__":
    asyncio.run(check())
