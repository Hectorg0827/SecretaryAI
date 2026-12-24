#!/usr/bin/env python3
"""Keep the registrar migration identical to the reviewed proposal.

backend/supabase/migrations/20261203031119_secretary_registrar_rpc.sql promotes
docs/compliance/sql-proposals/registrar_rpc_REVIEW_ONLY.sql to a versioned
migration. Until the proposal file is retired, CI that still exercises the
proposal must be exercising exactly the function and grants that production
applies. Read-only; never connects to a database.
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
PROPOSAL = ROOT / "docs" / "compliance" / "sql-proposals" / "registrar_rpc_REVIEW_ONLY.sql"
MIGRATION = ROOT / "backend" / "supabase" / "migrations" / "20261203031119_secretary_registrar_rpc.sql"
START = "CREATE OR REPLACE FUNCTION secretary_internal.register_owner_atomic("
END = "  TO secretary_registrar;\n"


def function_and_grants(sql: str, label: str) -> str:
    if sql.count(START) != 1:
        raise ValueError(f"{label}: expected exactly one register_owner_atomic definition")
    start = sql.index(START)
    end = sql.find(END, start)
    if end < 0:
        raise ValueError(f"{label}: EXECUTE grant to secretary_registrar not found")
    return sql[start:end + len(END)]


def main() -> int:
    proposal = function_and_grants(PROPOSAL.read_text(), PROPOSAL.name)
    migration_sql = MIGRATION.read_text()
    migration = function_and_grants(migration_sql, MIGRATION.name)
    errors = []
    if proposal != migration:
        errors.append("register_owner_atomic or its grants differ between the proposal and the migration")
    if "\nBEGIN;\n" not in migration_sql or not migration_sql.endswith("\nCOMMIT;\n"):
        errors.append("the migration must apply in one transaction (BEGIN; ... COMMIT;)")
    for message in errors:
        print("REGISTRAR MIGRATION PARITY ERROR:", message, file=sys.stderr)
    if errors:
        return 1
    print("PASS: registrar migration function and EXECUTE grants match the reviewed proposal byte for byte")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
