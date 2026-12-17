"""Exercise compiled Lola Home against the FastAPI watch routes without any network.

Run after building the web app. The store, auth and public reader are fixtures.
All requests are intercepted, even assets. No credentials or database required.
"""
import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

BACKEND = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BACKEND), str(BACKEND / "tests")]
from test_lola_watches import BASE, LINK, NOW, Pilot, QUOTE  # noqa: E402
from verify_frontend_browser import _fake_user_role  # noqa: E402


def exercise(browser, dist, width, evidence):
    case = Pilot()
    case.setUp()
    context = browser.new_context(viewport={"width": width, "height": 900}, service_workers="block")
    errors, calls = [], []
    origin = "https://pilot.invalid"
    token = _fake_user_role("owner")

    def respond(route):
        request = route.request
        url = urlsplit(request.url)
        path = url.path
        if url.netloc != "pilot.invalid":
            route.abort()
        elif path.startswith(BASE):
            if request.headers.get("authorization") != "Bearer " + token:
                errors.append("missing bearer header")
                return route.fulfill(status=401, body="")
            result = case.client.request(request.method, path + ("?" + url.query if url.query else ""),
                                         headers={"content-type": request.headers["content-type"]},
                                         content=request.post_data_buffer)
            calls.append((request.method, path))
            if result.status_code >= 400:
                errors.append((path, result.status_code))
            route.fulfill(status=result.status_code, content_type="application/json", body=result.content)
        elif path == "/api/settings/modules":
            route.fulfill(json={"watches": True})
        elif path == "/auth/me":
            route.fulfill(json={"id": case.user["sub"], "full_name": "Test Owner", "role": "owner"})
        elif path.startswith(("/api/", "/auth/")):
            if request.method != "GET":
                errors.append(("unexpected write", path))
            route.fulfill(json={})
        else:
            asset = (dist / (path.lstrip("/") or "index.html")).resolve()
            if asset.is_relative_to(dist) and asset.is_file():
                route.fulfill(path=str(asset))
            else:
                route.fulfill(status=404, body="")

    try:
        context.route("**/*", respond)
        context.add_init_script("localStorage.setItem('secretary_token'," + json.dumps(token) + ")")
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.set_default_timeout(5000)
        page.goto(origin + "/")
        desk = page.get_by_role("region", name="Lola private briefing")
        expect(desk).to_be_visible()

        def click(name):
            desk.get_by_role("button", name=name, exact=True).click()

        def ask(text):
            page.locator("#lola-question").fill(text)
            page.locator("#lola-question").press("Enter")
            expect(desk.get_by_text("Confirm watch", exact=True)).to_be_visible()

        def refresh():
            with page.expect_response(lambda r: r.url == origin + BASE):
                click("Refresh")
            expect(desk.locator("fieldset")).to_be_enabled()

        ask("Lola, watch NJ rules for RTDs")
        assert case.inbox()["watches"] == []
        click("Confirm watch")
        expect(desk.locator(".lw-watch")).to_have_count(1)
        # Execute the synchronous worker outside Playwright's event loop.
        with ThreadPoolExecutor(max_workers=1) as worker:
            assert worker.submit(case.tick).result()["checked"] == 1
            case.reader.links[LINK + "2"] = "Advisory on price lists"
            assert worker.submit(case.tick, NOW + timedelta(days=1)).result()["checked"] == 1
        with patch("app.proactive.api.now", return_value=NOW + timedelta(days=1, minutes=16)):
            refresh()
            expect(desk.locator("article h4")).to_have_text("Advisory on price lists")
            click("Prepare checklist")
            draft = desk.locator("article textarea")
            expect(draft).to_have_value(re.compile("Read the NJ source"))
            draft.fill("Compare dates with filing owner.")
            click("Save draft")
            expect(desk.get_by_role("button", name="Save draft")).to_be_disabled()
            page.reload()
            expect(desk.locator("article textarea")).to_have_value("Compare dates with filing owner.")
            click("Later")
            expect(desk.locator("fieldset > article")).to_have_count(0)
        with patch("app.proactive.api.now", return_value=NOW + timedelta(days=2, minutes=16)):
            refresh()
            expect(desk.locator("article textarea")).to_be_visible()
            click("Resolve")
            expect(desk.locator("fieldset > article")).to_have_count(0)
            desk.locator(".lw-watch > summary").first.click()
            upload = desk.locator('input[type="file"]')

            def upload_working_copy(product):
                with page.expect_response(lambda r: "/file?revision=" in r.url):
                    upload.set_input_files({"name": "work.csv", "mimeType": "text/csv",
                                            "buffer": ("Product\n" + product).encode()})

            upload_working_copy("Ta’mo en Alta")
            expect(desk.locator("fieldset > article")).to_contain_text("potential import issue")
            upload_working_copy("Tamo en Alta")
            expect(desk.locator("fieldset > article")).to_have_count(0)
            ask('Monitor supplier costs for "Fat & Juicy" in NJ')
            click("Confirm watch")
            expect(desk.locator(".lw-watch")).to_have_count(2)
            desk.locator(".lw-watch > summary").last.click()
            for name, amount in dict(QUOTE, retail_margin="20").items():
                desk.locator('input[name="' + name + '"]').fill(str(amount))
            click("Check quote")
            expect(desk.locator("fieldset > article")).to_contain_text("$7.60")
            click("Draft email")
            expect(desk.locator("fieldset > article textarea")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            if evidence:
                evidence.mkdir(parents=True, exist_ok=True)
                desk.screenshot(path=str(evidence / f"pilot-{width}.png"))
            assert len(case.inbox()["briefing"]) == 1
            assert ("POST", BASE + "/preview") in calls
            assert not errors, errors
        print(f"PASS {width}px, {len(calls)} API calls, private review and follow-up")
    finally:
        context.close()
        case.doCleanups()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path, default=BACKEND.parent / "frontend/dist")
    parser.add_argument("--chromium")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if not (args.dist / "index.html").is_file():
        parser.error("Build the frontend first")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=args.chromium)
        try:
            for size in (1280, 390):
                exercise(browser, args.dist.resolve(), size, args.screenshots)
        finally:
            browser.close()
