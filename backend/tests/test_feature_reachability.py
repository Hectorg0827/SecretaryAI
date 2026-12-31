"""Every built feature must have a way in, for the people meant to use it.

Two checks, so a finished server feature can never again be invisible:

1. Every API route is called by a screen (web, phone or desktop), or is listed
   in ``feature_reachability_known_gaps.json`` with a reason. A NEW route
   without a screen fails the build.
2. Every menu entry shown to a limited role opens data that role may read.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.main import app
from app.middleware.department_role_boundary import DEPARTMENT_ROLES, department_endpoint_allowed
from app.middleware.finance_role_boundary import FINANCE_EMPLOYEE_ROLES, finance_endpoint_allowed

ROOT = Path(__file__).resolve().parents[2]
GAPS = json.loads(Path(__file__).with_name("feature_reachability_known_gaps.json").read_text())
# Called by other systems (sign-in redirects, webhooks, the connector), not by a screen.
SYSTEM = re.compile(r"^(/health|/webhooks/|/auth/[a-z]+/callback|/api/billing/webhook|/api/agent/"
                    r"|/api/connectors/(tasks|task-result|heartbeat|error|register|sync-status))")


def _screen_paths() -> list[re.Pattern[str]]:
    found: set[str] = set()
    for base in ("frontend/src", "mobile/src", "desktop/src"):
        for file in (ROOT / base).rglob("*.ts*"):
            if ".test." in file.name or "node_modules" in file.parts:
                continue
            text = file.read_text(encoding="utf-8")
            for name, value in re.findall(r"const (\w+)\s*=\s*['\"`](/(?:api|auth)/[^'\"`\n]*)['\"`]", text):
                text = text.replace("${" + name + "}", value)
                text = re.sub(r"(\.\w+(?:<[^\n]*?>)?\()" + name + r"\b", lambda m, v=value: f"{m[1]}'{v}'", text)
            for _ in range(4):
                text = re.sub(r"\$\{[^{}]*\}", "*", text)
            for path in re.findall(r"[*'\"`](/(?:api|auth)/[^'\"`\s,)]*)", text):
                found.add(path.split("?")[0].rstrip("/"))
    return [re.compile("^" + "[^/]*".join(re.escape(part) for part in p.split("*")) + "$") for p in found]


def _routes() -> set[str]:
    return {re.sub(r"\{[^}]*\}", "x", path).rstrip("/") for path in app.openapi()["paths"]}


def test_every_route_has_a_screen_or_a_listed_reason():
    screens = _screen_paths()
    assert len(screens) > 150  # the scan itself must be working
    known = {re.sub(r"\{[^}]*\}", "x", path) for path in GAPS}
    missing = sorted(
        route for route in _routes()
        if not SYSTEM.match(route) and route not in known
        and not any(screen.match(route) for screen in screens)
    )
    assert not missing, (
        "These features have no screen. Add one, or list the route with a reason in "
        f"tests/feature_reachability_known_gaps.json: {missing}")


def test_known_gaps_all_carry_a_reason():
    assert all(isinstance(reason, str) and len(reason) >= 10 for reason in GAPS.values())


# One request each menu page cannot work without.
MENU_NEEDS = {
    "/tasks": ("GET", "/api/workspace/tasks"),
    "/knowledge": ("GET", "/api/workspace/knowledge"),
    "/onboarding": ("GET", "/api/workspace/onboarding/me"),
    "/team-link": ("GET", "/api/team-link/requests/incoming"),
    "/finance": ("GET", "/api/finance/workspace"),
    "/insights": ("GET", "/api/insights/price-book"),
    "/inventory": ("GET", "/api/inventory"),
    "/logistics": ("POST", "/api/logistics/warehouse/pick-plan"),
    "/compliance": ("GET", "/api/compliance/licenses"),
}


def _menu() -> dict[str, set[str]]:
    """Every screen offered by the menu, its tabs and All tools, with its roles."""
    source = (ROOT / "frontend/src/lib/navigation.ts").read_text(encoding="utf-8")
    named: dict[str, set[str]] = {}

    def roles_in(text: str) -> set[str]:
        found = set(re.findall(r"'([a-z_]+)'", text))
        for name in re.findall(r"\b([A-Z]{2,})\b", text):
            found |= named[name]
        return found

    for name, value in re.findall(r"^const ([A-Z]+)(?:: readonly Role\[\])? = (.*?);$", source, re.M | re.S):
        without = re.fullmatch(r"([A-Z]+)\.filter\(\(role\) => role !== '([a-z_]+)'\)", value)
        named[name] = named[without[1]] - {without[2]} if without else roles_in(value)
    entries = re.findall(r"\{ to: '([^']+)'.*?roles: (\[[^\]]*\]|[A-Z]+)", source)
    assert len(entries) == source.count("{ to: '") > 15
    menu = {to: roles_in(roles) for to, roles in entries}
    assert all(menu.values()) and set(MENU_NEEDS) <= set(menu)
    return menu


@pytest.mark.parametrize("role", sorted(FINANCE_EMPLOYEE_ROLES | DEPARTMENT_ROLES))
def test_menu_entries_open_for_limited_roles(role):
    allowed = finance_endpoint_allowed if role in FINANCE_EMPLOYEE_ROLES else department_endpoint_allowed
    for page, roles in _menu().items():
        if role not in roles or page not in MENU_NEEDS:
            continue
        method, path = MENU_NEEDS[page]
        assert allowed(role, method, path), f"{role} sees {page} in the menu but the server refuses it"


@pytest.mark.parametrize("path", sorted(
    f"/api/insights/{m}" for m in ("price-book", "price-waterfall", "pricing-health", "pricing-integrity",
                                   "pricing-suggestions", "cost-creep", "landed-price-builder")))
def test_pricing_specialist_reaches_every_pricing_page_and_nobody_else_does(path):
    assert finance_endpoint_allowed("pricing_billbacks", "GET", path)
    for role in ("ar_specialist", "ap_specialist", "finance_controller"):
        assert not finance_endpoint_allowed(role, "GET", path)


@pytest.mark.parametrize("path", ["/api/insights/price-book/../../admin", "/api/insights//price-book",
                                  "/api/insights/receivables", "/api/accounts", "/api/dashboard/summary",
                                  "/api/chat/message", "/api/team/members"])
def test_pricing_specialist_gets_nothing_broader(path):
    assert not finance_endpoint_allowed("pricing_billbacks", "GET", path)
