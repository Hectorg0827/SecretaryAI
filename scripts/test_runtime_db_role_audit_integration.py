"""Disposable PG17 test of the *authenticated* ordinary runtime principal.

This test never connects to the internet or any Supabase project, and never
prints credentials. It provisions the role with the reviewed production
migration, then verifies a real login, real effective privileges, and
fail-closed handling of a newly granted dangerous DELETE, BYPASSRLS or role
membership.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import asyncpg

from app.auth.runtime_role_audit import (
    audit_runtime_database_role,
    require_safe_runtime_database_role,
    validate_runtime_dsn_scope,
)

MIGRATION = (
    Path(__file__).resolve().parent.parent
    / "backend" / "supabase" / "migrations" / "20261203030547_secretary_runtime_role.sql"
)


async def check() -> None:
    if (
        os.environ.get("SECRETARYAI_TEST_DATABASE_ONLY") != "1"
        or os.environ.get("PGHOST") not in ("localhost", "127.0.0.1")
        or os.environ.get("PGUSER") != "postgres"
        or os.environ.get("PGDATABASE") != "sai"
    ):
        raise RuntimeError("Only disposable localhost PostgreSQL is permitted")
    host = os.environ["PGHOST"]
    port = os.environ.get("PGPORT", "5432")
    db = os.environ["PGDATABASE"]
    admin_dsn = f"postgresql://postgres:{os.environ['PGPASSWORD']}@{host}:{port}/{db}"
    safe_dsn = (
        "postgresql://secretary_runtime:CI_runtime_identity_only_20261116"
        f"@{host}:{port}/{db}"
    )
    assert validate_runtime_dsn_scope(safe_dsn)
    for unsafe in (
        admin_dsn,
        f"postgresql://service_role:any@{host}:{port}/{db}",
        "postgresql://secretary_runtime:test@not-a-localhost.example.invalid/sai",
    ):
        try:
            validate_runtime_dsn_scope(unsafe)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Unsafe database URL unexpectedly passed preflight")

    migration_sql = MIGRATION.read_text()
    admin = await asyncpg.connect(admin_dsn, statement_cache_size=0)
    try:
        # The reviewed production migration; applying it twice must be safe.
        await admin.execute(migration_sql)
        await admin.execute(migration_sql)
        # CI fixture ONLY: the migration deliberately leaves LOGIN off and
        # sets no password; operators enable it out of band.
        await admin.execute(
            "ALTER ROLE secretary_runtime LOGIN "
            "PASSWORD 'CI_runtime_identity_only_20261116'"
        )

        actual = await require_safe_runtime_database_role(database_url=safe_dsn)
        assert actual.passed
        assert actual.current_role == actual.session_role == "secretary_runtime"

        await admin.execute("GRANT DELETE ON public.companies TO secretary_runtime")
        bad = await audit_runtime_database_role(database_url=safe_dsn)
        assert "company_delete" in bad.failures, bad.failures
        try:
            await require_safe_runtime_database_role(database_url=safe_dsn)
        except RuntimeError as exc:
            assert "company_delete" in str(exc)
            assert "CI_runtime_identity_only_20261116" not in str(exc)
        else:
            raise AssertionError("Unsafe runtime grant was accepted")
        await admin.execute("REVOKE DELETE ON public.companies FROM secretary_runtime")

        await admin.execute("ALTER ROLE secretary_runtime BYPASSRLS")
        bad = await audit_runtime_database_role(database_url=safe_dsn)
        assert "rolbypassrls" in bad.failures, bad.failures
        await admin.execute("ALTER ROLE secretary_runtime NOBYPASSRLS")

        await admin.execute("GRANT service_role TO secretary_runtime")
        bad = await audit_runtime_database_role(database_url=safe_dsn)
        assert "member_of_other_role" in bad.failures, bad.failures
        await _expect_migration_refusal(admin, migration_sql, "member of any other role")
        await admin.execute("REVOKE service_role FROM secretary_runtime")

        # The migration never adopts an existing role with elevated attributes.
        await admin.execute("ALTER ROLE secretary_runtime CREATEDB")
        await _expect_migration_refusal(admin, migration_sql, "elevated attributes")
        await admin.execute("ALTER ROLE secretary_runtime NOCREATEDB")

        # A login already switched on belongs to a running app, which later
        # migrations have granted more. The migration must stop and take
        # nothing away.
        await admin.execute("GRANT SELECT ON public.companies TO secretary_runtime")
        await _expect_migration_refusal(admin, migration_sql, "already in use")
        assert await admin.fetchval(
            "SELECT has_table_privilege('secretary_runtime', 'public.companies', 'SELECT')"
        )
        assert (await require_safe_runtime_database_role(database_url=safe_dsn)).passed
        print(
            "PASS authenticated_runtime_identity_from_reviewed_migration_"
            "rejects_DELETE_BYPASSRLS_and_role_membership"
        )
    finally:
        if await admin.fetchval(
            "SELECT 1 FROM pg_roles WHERE rolname = 'secretary_runtime'"
        ):
            await admin.execute("DROP OWNED BY secretary_runtime")
            await admin.execute("DROP ROLE secretary_runtime")
        await admin.close()


async def _expect_migration_refusal(admin, migration_sql: str, reason: str) -> None:
    try:
        await admin.execute(migration_sql)
    except asyncpg.PostgresError as exc:
        assert reason in str(exc), str(exc)
        # The migration runs in its own BEGIN ... COMMIT, so the refusal leaves
        # that transaction aborted on this connection.
        await admin.execute("ROLLBACK")
    else:
        raise AssertionError("Migration accepted an unsafe existing secretary_runtime role")


if __name__ == "__main__":
    asyncio.run(check())
