"""Issue #206: company deletion must never wipe logistics history."""
from pathlib import Path

import pytest

from app.company_erasure.deletion_guard import (
    LOGISTICS_HISTORY_TABLES,
    CompanyHistoryRetainedError,
    assess_company_deletion,
    ensure_company_hard_delete_allowed,
)

CID = "11111111-1111-4111-8111-111111112061"
OTHER = "22222222-2222-4222-8222-222222222222"
ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "backend" / "supabase" / "migrations"


class _Resp:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db, table):
        self.db, self.table, self.filters = db, table, {}

    def select(self, *_a):
        return self

    def eq(self, k, v):
        self.filters[k] = v
        return self

    def limit(self, _n):
        return self

    def execute(self):
        behaviour = self.db.tables.get(self.table, [])
        if isinstance(behaviour, Exception):
            raise behaviour
        if behaviour == "malformed":
            return _Resp(None)
        self.db.seen.append((self.table, dict(self.filters)))
        return _Resp([r for r in behaviour if r.get("company_id") == self.filters.get("company_id")]
                     if not self.db.leak else behaviour)


class _DB:
    def __init__(self, tables, leak=False):
        self.tables, self.leak, self.seen = tables, leak, []

    def table(self, name):
        return _Query(self, name)


def test_history_blocks_hard_delete():
    db = _DB({"logistics_events": [{"company_id": CID}]})
    a = assess_company_deletion(db, CID)
    assert a.status == "BLOCKED_HISTORY_RETAINED"
    assert a.permits_hard_delete is False
    assert a.tables_with_history == ("logistics_events",)
    with pytest.raises(CompanyHistoryRetainedError):
        ensure_company_hard_delete_allowed(db, CID)


def test_lot_ledger_history_also_blocks():
    db = _DB({"inventory_lot_movements": [{"company_id": CID}]})
    assert assess_company_deletion(db, CID).tables_with_history == ("inventory_lot_movements",)


def test_every_query_is_tenant_scoped():
    db = _DB({"logistics_events": [{"company_id": OTHER}]})
    a = assess_company_deletion(db, CID)
    assert a.permits_hard_delete is True
    assert {t for t, _ in db.seen} == set(LOGISTICS_HISTORY_TABLES)
    assert all(f == {"company_id": CID} for _, f in db.seen)


def test_foreign_tenant_rows_fail_closed():
    db = _DB({"logistics_events": [{"company_id": OTHER}]}, leak=True)
    a = assess_company_deletion(db, CID)
    assert a.status == "BLOCKED_UNVERIFIED"
    assert a.permits_hard_delete is False


@pytest.mark.parametrize("behaviour", [RuntimeError("db down"), "malformed"])
def test_unreadable_ledger_fails_closed(behaviour):
    db = _DB({"logistics_events": behaviour})
    a = assess_company_deletion(db, CID)
    assert a.status == "BLOCKED_UNVERIFIED"
    assert "logistics_events" in a.unverified_tables
    with pytest.raises(CompanyHistoryRetainedError):
        ensure_company_hard_delete_allowed(db, CID)


@pytest.mark.parametrize("bad", ["", "not-a-uuid", None, "00000000-0000-0000-0000-000000000000"])
def test_invalid_company_id_blocked(bad):
    assert assess_company_deletion(_DB({}), bad).permits_hard_delete is False


def test_no_history_is_not_an_erasure_approval():
    a = assess_company_deletion(_DB({}), CID)
    assert a.permits_hard_delete is True
    assert "not an erasure approval" in a.explanation


def test_migration_switches_ledger_fk_to_restrict():
    raw = (MIGRATIONS / "20261221070000_logistics_company_delete_restrict.sql").read_text()
    sql = "\n".join(line.split("--", 1)[0] for line in raw.splitlines()).upper()
    assert "ON DELETE RESTRICT" in sql
    assert "ON DELETE CASCADE" not in sql
    assert "GRANT" not in sql  # privileges are not widened
    assert "DROP TRIGGER" not in sql


def test_every_history_ledger_migration_uses_restrict():
    sql = (MIGRATIONS / "20261221071000_import_inventory_traceability.sql").read_text()
    block = sql.split("CREATE TABLE IF NOT EXISTS public.inventory_lot_movements", 1)[1].split(");", 1)[0]
    assert "REFERENCES public.companies(id) ON DELETE RESTRICT" in block


def test_validate_schema_runs_the_db_regression():
    script = (ROOT / "scripts" / "validate_schema.sh").read_text()
    assert "scripts/test_logistics_company_delete_restrict.sql" in script
