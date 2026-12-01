"""Guard: background job code must never write exception text to logs.

Exceptions from provider adapters (QuickBooks Online, Google, Microsoft Graph,
Supabase) can carry credential-bearing URLs, tokens, response bodies and
customer data. Job code logs only the class name: type(exc).__name__.

Scanned: the Celery task modules (backend/tasks) and the scheduler job bodies
they run (backend/app/scheduler). Flagged:
  1. a logging or print call that uses a caught exception: exc, str(exc),
     f"{exc}", exc.args, exc.response.text, ...;
  2. log.exception(...), exc_info=... or the traceback module: a traceback
     repeats the exception's message;
  3. a caught exception's text put into a dict or an item assignment. Task
     results become log lines: the worker runs with --loglevel=info and Celery
     logs each return value ("Task ... succeeded in ...: <result>").

Like the @locked_task guard in tests/test_security_pass3.py, this scans source,
so the pattern cannot come back in a task that has no behaviour test.
"""
import ast
import pathlib

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
JOB_DIRS = (BACKEND / "tasks", BACKEND / "app" / "scheduler")
LOGGERS = {"log", "logger", "logging", "_log", "_logger", "LOG", "LOGGER"}
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "exception", "critical", "fatal", "log"}
TRACEBACK_CALLS = {"print_exc", "format_exc", "print_exception", "format_exception",
                   "format_exception_only"}
# Functions that turn an exception into a fixed, credential-free category.
SAFE_CLASSIFIERS = {"_safe_failure_code", "_safe_failure_reason"}


def _is_log_call(node) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id == "print"
    if not isinstance(node.func, ast.Attribute) or node.func.attr not in LOG_METHODS:
        return False
    owner = node.func.value
    owner_name = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", None)
    return owner_name in LOGGERS


def _uses_exception_text(node, name: str) -> bool:
    """True if `node` reads the caught exception `name` beyond its class."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if (node.func.id == "type" and len(node.args) == 1
                and isinstance(node.args[0], ast.Name) and node.args[0].id == name):
            return False
        if node.func.id in SAFE_CLASSIFIERS:
            return False
    if (isinstance(node, ast.Attribute) and node.attr == "__class__"
            and isinstance(node.value, ast.Name) and node.value.id == name):
        return False
    if isinstance(node, ast.Name):
        return node.id == name
    return any(_uses_exception_text(child, name) for child in ast.iter_child_nodes(node))


def unsafe_lines(source: str) -> list[int]:
    """Line numbers where exception text can reach a log."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if _is_log_call(node):
            if isinstance(node.func, ast.Attribute) and node.func.attr == "exception":
                found.add(node.lineno)
            for keyword in node.keywords:
                value = keyword.value
                if keyword.arg == "exc_info" and not (isinstance(value, ast.Constant) and not value.value):
                    found.add(node.lineno)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in TRACEBACK_CALLS
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "traceback"):
            found.add(node.lineno)
        if isinstance(node, ast.ExceptHandler) and node.name:
            for inner in ast.walk(node):
                if _is_log_call(inner):
                    values = [*inner.args, *(keyword.value for keyword in inner.keywords)]
                elif isinstance(inner, ast.Dict):
                    values = inner.values
                elif isinstance(inner, ast.Assign) and any(
                        isinstance(target, ast.Subscript) for target in inner.targets):
                    values = [inner.value]
                else:
                    continue
                if any(_uses_exception_text(value, node.name) for value in values):
                    found.add(inner.lineno)
    return sorted(found)


def job_files() -> list[pathlib.Path]:
    return sorted(path for folder in JOB_DIRS for path in folder.glob("*.py"))


def test_job_code_never_logs_exception_text():
    offenders = [
        f"{path.relative_to(BACKEND)}:{line}"
        for path in job_files()
        for line in unsafe_lines(path.read_text())
    ]
    assert offenders == [], (
        "Exception text can reach the logs here. Log type(exc).__name__ instead; "
        f"provider errors can hold tokens, URLs and customer data: {offenders}"
    )


def test_guard_scans_the_task_modules():
    """A moved folder must not turn the guard into a silent pass."""
    scanned = {path.relative_to(BACKEND).as_posix() for path in job_files()}
    assert {
        "tasks/base.py",
        "tasks/overnight.py",
        "tasks/morning_briefing.py",
        "tasks/sync_check.py",
        "tasks/inventory_alerts.py",
        "app/scheduler/inventory_alert_check.py",
        "app/scheduler/morning_briefing.py",
    } <= scanned


UNSAFE = {
    "raw exception": 'log.error("failed for %s: %s", company_id, exc)',
    "multi-line call": 'log.warning(\n    "failed: %s",\n    exc,\n)',
    "str()": 'log.error("failed: %s", str(exc))',
    "f-string": 'log.error(f"failed: {exc}")',
    "exception attribute": 'log.debug("failed: %s", exc.args)',
    "print": "print(exc)",
    "task result": 'results.append({"ok": False, "error": str(exc)})',
    "result item": 'result["error"] = repr(exc)',
    "log.exception": 'log.exception("failed")',
    "exc_info": 'log.error("failed", exc_info=True)',
    "traceback module": "log.error(traceback.format_exc())",
}

SAFE = {
    "class name": 'log.error("failed for %s: %s", company_id, type(exc).__name__)',
    "__class__": 'log.error("failed: %s", exc.__class__.__name__)',
    "result class name": 'results.append({"ok": False, "error": type(exc).__name__})',
    "fixed category": 'log.error("failed code=%s", _safe_failure_code(exc))',
    "constant message": 'log.error("failed")',
    "re-raise": 'raise RuntimeError("failed") from exc',
}


def _inside_handler(statement: str) -> str:
    body = "\n".join("    " + line for line in statement.splitlines())
    return f"try:\n    work()\nexcept Exception as exc:\n{body}\n"


@pytest.mark.parametrize("statement", list(UNSAFE.values()), ids=list(UNSAFE))
def test_guard_flags_unsafe_pattern(statement):
    assert unsafe_lines(_inside_handler(statement))


@pytest.mark.parametrize("statement", list(SAFE.values()), ids=list(SAFE))
def test_guard_allows_class_name_only(statement):
    assert unsafe_lines(_inside_handler(statement)) == []
