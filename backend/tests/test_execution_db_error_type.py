"""A failed email-database login says what kind of mistake it was, and nothing secret."""
import asyncpg
import pytest

from app.workflows.execution_gateway import ExecutionDatabaseUnavailable, PostgresDurableGateway

SECRET = "synthetic-secret"


@pytest.mark.asyncio
@pytest.mark.parametrize("dsn,error,expected", [
    (f"'postgresql://u:{SECRET}@h/db'", None, "ClientConfigurationError"),
    (f"postgresql://u:{SECRET}@h/db", asyncpg.InvalidPasswordError(f"bad {SECRET}"), "InvalidPasswordError"),
    (f"postgresql://u:{SECRET}@h/db", OSError(f"no route {SECRET}"), "OSError"),
])
async def test_only_the_error_type_is_logged(monkeypatch, caplog, dsn, error, expected):
    if error is not None:
        async def refuse(*_a, **_k):
            raise error
        monkeypatch.setattr(asyncpg, "connect", refuse)
    with pytest.raises(ExecutionDatabaseUnavailable) as raised:
        await PostgresDurableGateway(dsn)._call("SELECT 1")
    assert expected in caplog.text
    assert SECRET not in caplog.text and SECRET not in str(raised.value)
