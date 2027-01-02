#!/usr/bin/env python3
"""Cross-engine visual smoke: built SecretaryAI web UI at mobile and desktop sizes.

No staging service calls, no real data, no screenshots of user information.
Test tokens are deliberately NOT signed; backend authentication is not tested.
Real API staging and human visual-diff review remain independent release gates.

Requires: pip install playwright==1.48.0; python -m playwright install chromium firefox webkit
Invoke after starting Vite preview (serving the BUILT frontend dist folder):
  python backend/scripts/verify_frontend_browser.py --base-url http://127.0.0.1:4173
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import sync_playwright


def _ready(url: str) -> None:
    for _ in range(45):
        try:
            with urlopen(url + "/login", timeout=1) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError):
            time.sleep(1)
    raise AssertionError("The built frontend preview was not reachable")


def _fake_user_role(role: str) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"role": role, "sub": "test-user"}).encode()
    ).decode().rstrip("=")
    return "dummy." + payload + ".no-signature"


def _measure(page, label: str):
    values = page.evaluate("""() => ({
      viewportWidth: window.innerWidth,
      documentWidth: document.documentElement.scrollWidth,
      bodyWidth: document.body.scrollWidth,
    })""")
    assert values["documentWidth"] <= values["viewportWidth"] + 2, (
        label + " horizontal document overflow: " + str(values)
    )
    assert values["bodyWidth"] <= values["viewportWidth"] + 2, (
        label + " horizontal body overflow: " + str(values)
    )


# Staging-like switches: this smoke exercises the Logistics and Compliance pages.
MODULES_ON = {"logistics": True, "compliance": True, "computer_use": False}
# v1 production default (docs/ACTION_PLAN_TO_LAUNCH.md step 1.6).
MODULES_OFF = {"logistics": False, "compliance": False, "computer_use": False}


def _mock_internal_api(context, modules=None):
    # No actual backend/API/credentials; static UI and CSS only.
    # Supply the minimal correct contracts for modules exercised by this smoke.
    module_switches = MODULES_ON if modules is None else modules

    def respond(route):
        path = route.request.url.split("?", 1)[0]
        if path.endswith("/api/settings/modules"):
            payload = module_switches
        elif path.endswith("/api/dashboard/summary"):
            payload = {
                "accounts": {"healthy": 12, "slowing": 3, "at_risk": 1, "dormant": 1, "unknown": 2},
                "inventory_alerts": [], "inventory_unassessed": 2, "inventory_count_errors": 0,
                "pending_actions": 2, "unread_emails": 4,
                "generated_at": "2026-12-29T12:00:00Z", "snapshot_stale": False,
            }
        elif path.endswith("/api/dashboard/sales"):
            payload = {
                "total_revenue": 15000, "order_count": 30, "avg_order_value": 500,
                "vs_prior_period_pct": 8, "top_account": "Synthetic example account",
                "chart_data": [
                    {"date": "2026-12-01", "revenue": 3000, "order_count": 6},
                    {"date": "2026-12-02", "revenue": 5000, "order_count": 10},
                    {"date": "2026-12-03", "revenue": 7000, "order_count": 14},
                ],
            }
        elif path.endswith("/api/compliance/setup-status"):
            payload = {
                "is_setup": False, "missing": ["federal_permit", "state_license"],
                "products_count": 0, "licenses_count": 0, "federal_permits_count": 0,
                "distributors_count": 0, "brand_registrations_count": 0,
            }
        elif path.endswith("/api/compliance/status"):
            payload = {
                "overall": "ok", "critical_alerts": 0, "warning_alerts": 0,
                "active_states": 0, "total_products": 0,
                "deadlines_due_7_days": 0, "state_status": {},
            }
        elif path.endswith("/api/compliance/department/market-access/options"):
            payload = {"states": ["NY", "MA"], "programs": ["nonresident_vendor", "out_of_state_supplier"],
                       "categories": ["wine", "beer", "spirits"], "research_sources": {"MA": "https://www.mass.gov/"},
                       "agency_directory": "https://www.ttb.gov/business-central/alcohol-beverage-control-boards/",
                       "checklist": {"scope": "Confirm exact scope"}}
        elif path.endswith("/api/compliance/department/market-access/applications"):
            payload = {"applications": [], "summary": {"count": 0, "status_counts": {}, "renewal_attention": 0,
                                                         "clearance": "not_determined"}}
        elif path.endswith("/api/compliance/department/market-access/catalog"):
            payload = {"products": [{"item_id": "test", "name": "Synthetic wine", "sku": "W1",
                                     "status": "missing_registry"}], "count": 1, "matched": 0}
        elif path.endswith("/api/compliance/department/official"):
            payload = {"rules": [{"key": "test"}], "count": 1, "confirmed": 0}
        elif any(path.endswith(suffix) for suffix in (
            "/api/compliance/alerts", "/api/compliance/deadlines",
            "/api/compliance/licenses", "/api/compliance/federal-permits",
            "/api/compliance/brand-registrations",
        )):
            payload = []
        else:
            payload = {}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(payload))
    context.route(re.compile(r"/api/|/auth/me(?:[/?]|$)"), respond)


def _login_and_register(browser, engine: str, base: str, artifacts: Path, width: int, height: int):
    context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
    page = context.new_page()
    page.goto(base + "/login", wait_until="networkidle")
    assert page.get_by_role("heading", name="Welcome back").is_visible()
    email = page.get_by_label("Email address")
    password = page.get_by_label("Password")
    assert email.is_visible() and password.is_visible()
    assert page.get_by_role("button", name="Sign in").is_disabled()
    _measure(page, "login " + str(width))
    background = page.locator(".min-h-dvh").first.evaluate(
        "(element) => getComputedStyle(element).backgroundColor"
    )
    # Lion BI uses its approved light surface on login too, not the former
    # SecretaryAI slate theme. Validate the actual rendered background.
    assert background == "rgb(247, 248, 250)", (
        "Lion BI light login background missing: " + background
    )
    assert page.get_by_text("LION BUSINESS INTELLIGENCE", exact=True).is_visible()
    page.screenshot(path=str(artifacts / (engine + "-login-" + str(width) + ".png")), full_page=True)
    page.goto(base + "/register", wait_until="networkidle")
    assert page.get_by_role("heading", name="Create your account").is_visible()
    assert page.get_by_label("Company name").is_visible()
    _measure(page, "register " + str(width))
    page.screenshot(path=str(artifacts / (engine + "-register-" + str(width) + ".png")), full_page=True)
    page.goto(base + "/logistics", wait_until="networkidle")
    assert page.get_by_role("heading", name="Welcome back").is_visible(), (
        "Unauthenticated protected navigation did not redirect to login"
    )
    context.close()


def _authenticated_navigation(browser, engine: str, base: str, artifacts: Path, width: int, height: int):
    mobile = width < 768
    context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
    context.add_init_script(
        "localStorage.setItem('secretary_token', " + json.dumps(_fake_user_role("owner")) + ");"
    )
    _mock_internal_api(context)
    page = context.new_page()
    page.goto(base + "/logistics", wait_until="networkidle")
    assert page.get_by_role("heading", name="Logistics Manager").is_visible()
    aside = page.locator("#secretaryai-sidebar")
    assert aside.count() == 1
    if mobile:
        assert aside.evaluate("(element) => element.inert") is True, (
            "Offscreen mobile links are keyboard reachable before opening"
        )
        open_btn = page.get_by_role("button", name="Open navigation")
        assert open_btn.is_visible()
        aside_box = aside.bounding_box()
        assert aside_box is not None and aside_box["x"] < 0, (
            "Mobile nav unexpectedly covers page on first load"
        )
        open_btn.click()
        assert open_btn.get_attribute("aria-expanded") == "true"
        assert aside.evaluate("(element) => element.inert") is False
        assert aside.get_attribute("role") == "dialog"
        assert aside.get_attribute("aria-modal") == "true"
        close_button = page.get_by_role("button", name="Close navigation", exact=True)
        assert close_button.evaluate("(element) => document.activeElement === element"), "Drawer must focus close control on open"
        page.keyboard.press("Shift+Tab")
        assert aside.locator("summary").evaluate("(element) => document.activeElement === element"), (
            "Shift+Tab leaked out of navigation modal"
        )
        page.keyboard.press("Tab")
        assert close_button.evaluate("(element) => document.activeElement === element"), "Tab did not wrap to first control"
        page.wait_for_function("document.querySelector('#secretaryai-sidebar').getBoundingClientRect().left >= -1")
        page.screenshot(path=str(artifacts / (engine + "-navigation-open-" + str(width) + ".png")))
        # Sign out sits inside the account section and must work by keyboard too.
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Enter")
        sign_out = aside.get_by_role("button", name="Sign out")
        assert sign_out.is_visible(), "Account section did not open from the keyboard"
        close_button.focus()
        page.keyboard.press("Shift+Tab")
        assert sign_out.evaluate("(element) => document.activeElement === element"), "Sign out is not reachable by keyboard"
        aside.get_by_role("link", name="Operations", exact=True).click()
        assert open_btn.get_attribute("aria-expanded") == "false"
        assert open_btn.evaluate("(element) => document.activeElement === element"), "Route dismissal did not restore opener focus"
        assert aside.evaluate("(element) => element.inert") is True
        page.wait_for_function("document.querySelector('#secretaryai-sidebar').getBoundingClientRect().right <= 1")
        open_btn.click()
        page.keyboard.press("Escape")
        assert open_btn.get_attribute("aria-expanded") == "false", "Escape did not close mobile navigation"
        assert open_btn.evaluate("(element) => document.activeElement === element"), "Escape dismissal did not restore opener focus"
        assert aside.evaluate("(element) => element.inert") is True
        # Every other screen of the area is one tap away in its tabs.
        page.get_by_role("navigation", name="Operations screens").get_by_role("link", name="Logistics").click()
        page.get_by_role("heading", name="Logistics Manager").wait_for(state="visible", timeout=5000)
    else:
        assert page.get_by_role("button", name="Open navigation").is_hidden()
        assert aside.evaluate("(element) => element.inert") is False, (
            "Desktop sidebar must not remain inert"
        )
        aside_box = aside.bounding_box()
        assert aside_box is not None and 0 <= aside_box["x"] <= 1
        assert aside_box["width"] >= 200

    assert aside.get_by_role("link", name="Lola Conversations").count() == 0, (
        "Redundant Lola Conversations navigation must be removed"
    )
    lola = page.get_by_role("button", name="Ask Lola about this page")
    assert lola.is_visible(), "Operational workspaces need a contextual floating Lola launcher"
    lola.click()
    panel = page.get_by_role("dialog", name="Lola contextual assistant")
    assert panel.is_visible()
    assert "logistics" in panel.inner_text().lower()
    panel.get_by_role("button", name="Close Lola assistant").first.click()
    assert page.get_by_role("dialog", name="Lola contextual assistant").count() == 0

    page.get_by_role("button", name="Purchase Orders").click()
    # Correct tab switch is verified through the changed active button styling.
    assert "bg-blue-600" in page.get_by_role("button", name="Purchase Orders").get_attribute("class")
    _measure(page, "logistics " + str(width))
    page.screenshot(path=str(artifacts / (engine + "-logistics-" + str(width) + ".png")))

    # Lola-first home: verify the actual built UI without a backend account.
    page.goto(base + "/", wait_until="networkidle")
    orb = page.get_by_role("button", name="Open Lola conversation")
    assert orb.is_visible(), "The official Lola orb must be operable on desktop and mobile"
    # Lola is now volumetric CSS, not a transparent PNG pasted into a circle.
    assert orb.locator("img").count() == 0, "Legacy flat Lola orb must not return"
    glass = orb.locator(".lola-orb__glass")
    assert glass.is_visible(), "Missing Lola optical-glass sphere"
    assert orb.locator(".lola-orb__plasma").count() == 3, "Missing animated Lola currents"
    assert orb.locator(".lola-orb__orbit").count() == 3, "Missing orbital depth layers"
    assert orb.locator("svg.lola-orb__ribbons").is_visible(), (
        "Lola must render her intertwined vector energy signature"
    )
    assert orb.locator(".lola-orb__ribbon--blue").count() == 1, (
        "Missing blue orbital ribbon"
    )
    assert orb.locator(".lola-orb__ribbon--gold").count() == 1, (
        "Missing gold orbital ribbon"
    )
    assert glass.evaluate(
        "(element) => getComputedStyle(element).backgroundImage !== 'none'"
    ), "Lola sphere must have a real rendered gradient"
    assert orb.locator(".lola-orb__body").evaluate(
        "(element) => window.matchMedia('(prefers-reduced-motion: reduce)').matches"
        " || getComputedStyle(element).animationName.includes('lola-breath')"
    ), "Lola must animate in normal motion mode and honor reduced-motion preference"
    assert orb.get_attribute("data-state") in ("idle", "hover"), "Orb should be calm before interaction"
    orb.click()
    assert page.get_by_role("main", name="Lola conversation workspace").is_visible()
    assert page.get_by_role("dialog", name="Lola conversation").count() == 0, (
        "Lola should never open a duplicate chat modal on the main screen"
    )
    assert page.get_by_role("button", name="Overview").is_visible()
    page.get_by_role("button", name="Overview").click()
    assert page.get_by_role("heading", name=re.compile("Good morning|Good afternoon|Good evening")).is_visible()
    toggle = page.get_by_role("button", name="Automatic Lola voice greeting off")
    assert toggle.is_visible(), "Voice greeting must default off"
    toggle.click()
    assert page.get_by_role("button", name="Automatic Lola voice greeting on").is_visible()
    page.get_by_role("button", name="Automatic Lola voice greeting on").click()
    assert page.get_by_role("button", name="Automatic Lola voice greeting off").is_visible()
    assert page.get_by_label("Ask Lola").is_visible()
    assert page.get_by_text("I'm Lola").is_visible(), "Home must introduce Lola by name"
    assert page.locator(".lola-home .lionbi-brand").count() == 0, (
        "Lola Home must not duplicate the Lion BI brand"
    )
    if mobile:
        assert page.get_by_role("button", name="Open navigation").is_visible()
    _measure(page, "lola home " + str(width))
    page.screenshot(path=str(artifacts / (engine + "-lola-home-" + str(width) + ".png")), full_page=True)

    # Compliance must never trap users behind an undismissable onboarding wizard.
    page.goto(base + "/compliance", wait_until="networkidle")
    assert page.get_by_role("heading", name="Compliance Control Center").is_visible(), (
        "Owner must be able to enter Compliance"
    )
    setup = page.get_by_role("dialog", name="Compliance setup")
    # The mocked API does not represent a real company onboarding state.
    # Launch manually when the wizard did not auto-open; validate both paths.
    if not setup.is_visible():
        page.get_by_role("button", name="Open compliance setup").click()
    setup.wait_for(state="visible", timeout=5000)
    assert setup.get_attribute("aria-modal") == "true"
    assert setup.get_by_role("button", name="Close compliance setup").is_visible()
    page.screenshot(path=str(artifacts / (engine + "-compliance-setup-" + str(width) + ".png")))
    setup.get_by_role("button", name="Close compliance setup").click()
    setup.wait_for(state="hidden", timeout=5000)
    page.get_by_role("button", name="Open compliance setup").click()
    setup.wait_for(state="visible", timeout=5000)
    setup.get_by_role("button", name="Exit compliance setup and return to dashboard").click()
    setup.wait_for(state="hidden", timeout=5000)
    page.get_by_role("button", name="Open compliance setup").click()
    setup.wait_for(state="visible", timeout=5000)
    page.keyboard.press("Escape")
    setup.wait_for(state="hidden", timeout=5000)
    _measure(page, "compliance " + str(width))
    page.get_by_role("button", name="Market Access", exact=True).click()
    page.get_by_role("heading", name="Market access", exact=True).wait_for()
    page.get_by_role("button", name="New application").click()
    page.get_by_label("Home state").select_option("NY")
    page.get_by_label("Destination state").select_option("MA")
    page.get_by_label("Program (to confirm)").select_option("nonresident_vendor")
    page.get_by_label("Product category").select_option("wine")
    page.get_by_label("Intended activity and receiving party").fill("Supply licensed wholesalers")
    assert page.get_by_role("button", name="Create draft").is_enabled()
    assert page.get_by_role("link", name="Official agency research starting point").is_visible()
    assert page.get_by_role("link", name="TTB directory of state and local alcohol authorities").is_visible()
    _measure(page, "market access " + str(width))
    page.screenshot(path=str(artifacts / (engine + "-market-access-" + str(width) + ".png")), full_page=True)
    context.close()


def _reports_layout(browser, engine: str, base: str, artifacts: Path, width: int, height: int):
    """Exercise the actual compiled command center, role-filtered report links and search."""
    context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
    context.add_init_script(
        "localStorage.setItem('secretary_token', " + json.dumps(_fake_user_role("owner")) + ");"
    )
    _mock_internal_api(context, modules=MODULES_OFF)
    try:
        page = context.new_page()
        page.goto(base + "/dashboard", wait_until="networkidle")
        assert page.get_by_role("heading", name="Command center", exact=True).is_visible()
        assert page.locator("#secretaryai-sidebar a[href='/dashboard']").count() == 1
        sales = page.get_by_role("region", name="Sales performance")
        assert sales.get_by_text("Synthetic example account", exact=True).is_visible()
        assert sales.locator(".recharts-surface").count() >= 1
        assert page.get_by_role("navigation", name="Quick reports").get_by_role(
            "link", name="Sales detail", exact=True
        ).get_attribute("href") == "/insights/sales-report"
        briefing = page.get_by_text("Morning briefing & weekly report", exact=True)
        disclosure = briefing.locator("xpath=ancestor::details")
        assert disclosure.evaluate("(element) => !element.open")
        assert sales.evaluate(
            "(element) => element.compareDocumentPosition(document.querySelector('main details')) & Node.DOCUMENT_POSITION_FOLLOWING"
        )
        _measure(page, "command center " + str(width))
        page.screenshot(path=str(artifacts / (engine + "-command-center-" + str(width) + ".png")))
        briefing.click()
        assert disclosure.evaluate("(element) => element.open")
        briefing.click()
        # Navigate via the visible Report library button, not a direct URL.
        page.locator("main header a[href='/insights']").click()
        page.get_by_role("heading", name="Report library", exact=True).wait_for()
        search = page.get_by_role("searchbox", name="Find a report")
        search.fill("no-match-for-this-report-98765")
        assert page.get_by_text("No matching reports.", exact=True).is_visible()
        assert page.locator("main a[href^='/insights/']").count() == 0
        search.fill("")
        assert page.locator("main a[href='/insights/sales-report']").count() == 1
        page.get_by_role("combobox", name="Category").select_option("Finance")
        assert page.locator("main section[aria-label='Finance']").count() == 1
        category = page.get_by_role("combobox", name="Category")
        # Long categories must remain reachable inside the overflow-hidden app shell.
        category.select_option("Growth")
        library = page.get_by_role("region", name="Report library", exact=True)
        growth_links = library.locator("section[aria-label='Growth'] a[href^='/insights/']")
        assert growth_links.count() >= 10, "Growth fixture must exercise a long list"
        assert library.evaluate("""element => {
          const overflow = getComputedStyle(element).overflowY;
          return ['auto', 'scroll'].includes(overflow) && element.scrollHeight > element.clientHeight;
        }"""), "Report library must have a bounded vertical scroll region"
        last = growth_links.last
        last.scroll_into_view_if_needed()
        assert library.evaluate("element => element.scrollTop > 0"), "Long report list did not scroll"
        assert last.evaluate("""element => {
          const rect = element.getBoundingClientRect();
          const hit = document.elementFromPoint(rect.left + rect.width / 2, rect.top + rect.height / 2);
          return hit !== null && element.contains(hit);
        }"""), "Last Growth report is not reachable by pointer after scrolling"
        library.evaluate("element => { element.scrollTop = 0; }")
        category.select_option("")
        _measure(page, "report library " + str(width))
        page.screenshot(path=str(artifacts / (engine + "-report-library-" + str(width) + ".png")))
    finally:
        context.close()

    # Existing viewer UI may open the dashboard, but cannot display the owner
    # chart, owner-only quick links or report-library links.
    context = browser.new_context(viewport={"width": width, "height": height})
    context.add_init_script(
        "localStorage.setItem('secretary_token', " + json.dumps(_fake_user_role("viewer")) + ");"
    )
    _mock_internal_api(context, modules=MODULES_OFF)
    try:
        page = context.new_page()
        page.goto(base + "/dashboard", wait_until="networkidle")
        assert page.get_by_role("heading", name="Command center", exact=True).is_visible()
        assert page.get_by_role("region", name="Sales performance").count() == 0
        assert page.get_by_role("navigation", name="Quick reports").count() == 0
        assert page.locator("main a[href='/insights']").count() == 0
        _measure(page, "viewer command center " + str(width))
    finally:
        context.close()


def _switched_off_modules_are_hidden(browser, base: str, width: int, height: int):
    """v1 default: Logistics and Compliance are hidden and old bookmarks go home."""
    context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1)
    context.add_init_script(
        "localStorage.setItem('secretary_token', " + json.dumps(_fake_user_role("owner")) + ");"
    )
    _mock_internal_api(context, modules=MODULES_OFF)
    page = context.new_page()
    for path in ("/logistics", "/compliance"):
        page.goto(base + path, wait_until="networkidle")
        page.wait_for_function("window.location.pathname === '/'", timeout=5000)
    aside = page.locator("#secretaryai-sidebar")
    assert aside.count() == 1
    for label in ("Logistics", "Compliance"):
        assert aside.get_by_role("link", name=label, exact=True).count() == 0, (
            label + " must be hidden from the menu when the server switches it off"
        )
    # With both off, the area still has Inventory and Supplier Orders.
    assert aside.locator("a", has_text="Operations").count() == 1
    page.goto(base + "/tools", wait_until="networkidle")
    assert page.locator("main a[href='/logistics'], main a[href='/compliance']").count() == 0
    assert page.locator("main a[href='/insights']").count() == 1
    context.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:4173")
    parser.add_argument("--screenshots", default="frontend/browser-artifacts")
    args = parser.parse_args()
    base = args.base_url.rstrip("/")
    if base not in ("http://127.0.0.1:4173", "http://localhost:4173"):
        raise SystemExit("Browser smoke may target only the local built preview server")
    artifacts = Path(args.screenshots)
    artifacts.mkdir(parents=True, exist_ok=True)
    _ready(base)
    with sync_playwright() as playwright:
        for engine in ("chromium", "firefox", "webkit"):
            browser = getattr(playwright, engine).launch(headless=True)
            try:
                for width, height in ((390, 844), (1440, 900)):
                    _login_and_register(browser, engine, base, artifacts, width, height)
                    _authenticated_navigation(browser, engine, base, artifacts, width, height)
                    _switched_off_modules_are_hidden(browser, base, width, height)
                    _reports_layout(browser, engine, base, artifacts, width, height)
                print("PASS: " + engine + " mobile/desktop, keyboard and layout checks")
            finally:
                browser.close()
    print("PASS: local Chromium, Firefox and WebKit browser acceptance (6 viewports), "
          "login/register, modal keyboard focus, protected navigation, switched-off module hiding, "
          "CSS and overflow, command center and report library")
    print("Screenshots are evidence for manual comparison, NOT approved visual baselines")


if __name__ == "__main__":
    main()
