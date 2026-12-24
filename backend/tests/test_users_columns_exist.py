"""Every column the backend reads from `users` must exist in the migrations.

The in-memory test databases accept any column name, so a wrong one passes
every other test and fails only against real Postgres. That happened: Team Link
and the sales reports asked for `users.name`, but the column is `full_name`.
"""
import ast
import re
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
MIGRATIONS = (BACKEND.parent / "supabase" / "migrations", BACKEND / "supabase" / "migrations")
CONSTRAINT_WORDS = {"check", "constraint", "foreign", "primary", "unique"}


def _users_columns() -> set[str]:
    columns: set[str] = set()
    for path in sorted((p for folder in MIGRATIONS for p in folder.glob("*.sql")), key=lambda p: p.name):
        sql = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8")).lower()
        created = re.search(
            r"create table (?:if not exists )?(?:public\.)?users\s*\((.*?)\n\)\s*;", sql, re.S)
        # backend/supabase/migrations also keeps an early schema draft that was
        # never the live users table; only its later changes count.
        if created and path.parent == MIGRATIONS[0]:
            names = re.findall(r"^\s+([a-z_]+)\s", created.group(1), re.M)
            columns |= set(names) - CONSTRAINT_WORDS
        for change in re.findall(
                r"alter table (?:if exists )?(?:only )?(?:public\.)?users\s([^;]*);", sql):
            columns |= set(re.findall(r"add column (?:if not exists )?([a-z_]+)", change))
    return columns


def _selected_columns(source: str) -> list[tuple[int, str]]:
    """(line, column) for each `.table("users").select(...)` with a known string."""
    tree = ast.parse(source)
    constants = {
        target.id: node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets if isinstance(target, ast.Name)
    }

    def text(node):
        if isinstance(node, ast.Name):
            return constants.get(node.id)
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "select"):
            continue
        source_call = node.func.value
        if not (isinstance(source_call, ast.Call) and isinstance(source_call.func, ast.Attribute)
                and source_call.func.attr == "table" and source_call.args
                and text(source_call.args[0]) == "users"):
            continue
        for arg in node.args:
            found += [(node.lineno, c.strip()) for c in (text(arg) or "").split(",") if c.strip()]
    return found


def test_every_users_column_the_backend_selects_exists():
    columns = _users_columns()
    assert {"id", "company_id", "email", "full_name", "role", "is_active"} <= columns
    assert "name" not in columns
    checked, missing = 0, []
    for folder in ("app", "tasks"):
        for path in (BACKEND / folder).rglob("*.py"):
            for line, column in _selected_columns(path.read_text(encoding="utf-8")):
                checked += 1
                if column != "*" and column not in columns:
                    missing.append(f"{path.relative_to(BACKEND)}:{line} selects users.{column}")
    assert checked > 50, "the scan found too few lookups to be trusted"
    assert not missing, "\n".join(missing)


@pytest.mark.parametrize("source", [
    'db.table("users").select("id,name").eq("id", 1)',
    'COLS = "id,name"\ndb.table("users").select(COLS)',
])
def test_the_scan_detects_a_wrong_column(source):
    assert "name" in {column for _, column in _selected_columns(source)}
