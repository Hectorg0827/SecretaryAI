"""Phone-width layout check for the built Lion BI web app (main pages).

Usage:
  cd frontend && npx vite build --outDir <dist>
  [CHROMIUM_EXECUTABLE=<chrome>] python e2e/verify_web_phone_viewports.py <dist>

What it checks, at 360, 390 and 414 px wide (plus 1024 px as a control) for
Lola home (/), Dashboard (/dashboard) and Inbox/approvals (/inbox):
  * the page renders its main content without a JavaScript error;
  * nothing makes the page scroll sideways (no horizontal overflow);
  * the mobile navigation button is visible on phones and the drawer opens;
  * no tappable control on the page is narrower than 24 px.

The build is served only on 127.0.0.1. Every API call is answered locally
with synthetic, clearly fake data; any other outbound request is blocked.
It does not test a real device, real data, or the native mobile app.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

HOST, PORT = "127.0.0.1", 8791
ORIGIN = f"http://{HOST}:{PORT}"
PHONE_WIDTHS = (360, 390, 414)
DESKTOP_WIDTH = 1024
PAGES = {
    "/": "Lola home",
    "/dashboard": "Dashboard",
    "/inbox": "Inbox and approvals",
}


def _token(role: str = "owner") -> str:
    def enc(obj: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")
    payload = {"sub": "synthetic-user", "company_id": "synthetic-company", "role": role,
               "exp": int(time.time()) + 3600, "scope": "access"}
    return f"{enc({'alg': 'none'})}.{enc(payload)}.synthetic-signature"


# Synthetic responses. Anything not listed gets an empty object.
FAKE = {
    "/auth/me": {"id": "synthetic-user", "full_name": "Synthetic Owner", "role": "owner"},
    "/api/settings/modules": {"logistics": True, "compliance": False, "computer_use": False},
    "/api/dashboard/summary": {
        "revenue_mtd": "12500.00", "open_orders": 4, "low_stock_count": 2,
        "at_risk_accounts": 1, "as_of": "2026-12-21T08:00:00Z", "source_system": "synthetic",
    },
    "/api/feed": {"events": [], "items": []},
    "/api/actions/pending": {"actions": [], "items": [], "count": 0},
    "/api/inbox": {"messages": [], "items": [], "threads": []},
    "/api/inbox/messages": {"messages": [], "items": []},
    "/api/notifications": {"notifications": [], "unread": 0},
    "/api/billing/entitlements": {"billing_enabled": False, "plan_id": None, "plan": None,
                                  "entitlements": [], "upgrades": []},
}


class _SpaHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):  # quiet
        pass

    def send_head(self):
        path = Path(self.translate_path(self.path))
        if not path.exists() or path.is_dir() and not (path / "index.html").exists():
            self.path = "/index.html"
        return super().send_head()


def _serve(dist: Path) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((HOST, PORT), partial(_SpaHandler, directory=str(dist)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _route(route):
    url = route.request.url
    parsed = urlparse(url)
    if not url.startswith(ORIGIN):
        route.abort()
        return
    if parsed.path.startswith("/api/") or parsed.path.startswith("/auth/"):
        body = FAKE.get(parsed.path.rstrip("/") or "/", {})
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
        return
    route.continue_()


LAYOUT_PROBE = """() => {
  const doc = document.documentElement;
  const tooSmall = Array.from(document.querySelectorAll('main button, main a[href]'))
    .filter((el) => {
      const r = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && style.visibility !== 'hidden' && (r.width < 24 || r.height < 24);
    })
    .map((el) => (el.getAttribute('aria-label') || el.textContent || el.outerHTML).trim().slice(0, 60));
  const wide = Array.from(document.querySelectorAll('body *'))
    .filter((el) => el.getBoundingClientRect().right > window.innerWidth + 1
                    && getComputedStyle(el).position !== 'fixed'
                    && !el.closest('[aria-hidden="true"], .overflow-x-auto, .overflow-auto, .overflow-x-scroll'))
    .slice(0, 5)
    .map((el) => el.tagName + '.' + String(el.className).slice(0, 60));
  return {
    scrollWidth: doc.scrollWidth, innerWidth: window.innerWidth,
    textLength: (document.querySelector('main')?.innerText || '').trim().length,
    tooSmall, wide,
  };
}"""


def check(dist: Path) -> list[str]:
    failures: list[str] = []
    server = _serve(dist)
    try:
        with sync_playwright() as playwright:
            # Optional: point at an already-installed Chromium/Chrome binary.
            executable = os.environ.get("CHROMIUM_EXECUTABLE") or None
            browser = playwright.chromium.launch(headless=True, executable_path=executable)
            try:
                for width in (*PHONE_WIDTHS, DESKTOP_WIDTH):
                    for path, label in PAGES.items():
                        context = browser.new_context(
                            viewport={"width": width, "height": 800},
                            is_mobile=width < 768, has_touch=width < 768,
                        )
                        context.add_init_script(
                            f"localStorage.setItem('secretary_token', {json.dumps(_token())});")
                        page = context.new_page()
                        errors: list[str] = []
                        page.on("pageerror", lambda exc, errors=errors: errors.append(str(exc)))
                        page.route("**/*", _route)
                        page.goto(ORIGIN + path, wait_until="networkidle")
                        page.wait_for_timeout(300)
                        where = f"{label} at {width}px"
                        result = page.evaluate(LAYOUT_PROBE)
                        if errors:
                            failures.append(f"{where}: JavaScript error: {errors[0][:160]}")
                        if result["textLength"] == 0:
                            failures.append(f"{where}: main content is empty")
                        if result["scrollWidth"] > result["innerWidth"] + 1:
                            failures.append(
                                f"{where}: scrolls sideways ({result['scrollWidth']}px content in "
                                f"{result['innerWidth']}px screen): {result['wide']}")
                        if width < 768:
                            if result["tooSmall"]:
                                failures.append(f"{where}: controls under 24px: {result['tooSmall'][:5]}")
                            menu = page.get_by_role("button", name="Open navigation")
                            if not menu.is_visible():
                                failures.append(f"{where}: no visible navigation button")
                            else:
                                menu.click()
                                # The drawer slides in over a 200 ms CSS transition; a fixed
                                # 200 ms wait races it on slow runners. Wait (up to 3 s) for the
                                # slide to finish, then apply the same on-screen check below.
                                try:
                                    page.wait_for_function(
                                        """(w) => {
                                            const el = document.getElementById('secretaryai-sidebar');
                                            if (!el) return false;
                                            const r = el.getBoundingClientRect();
                                            return r.left >= -1 && r.right <= w + 1;
                                        }""",
                                        arg=width,
                                        timeout=3000,
                                    )
                                except Exception:
                                    pass  # the bounding-box check below records the failure
                                nav = page.locator("#secretaryai-sidebar")
                                box = nav.bounding_box()
                                if not box or box["x"] < -1 or box["x"] + box["width"] > width + 1:
                                    failures.append(f"{where}: navigation drawer does not open on screen")
                        elif page.get_by_role("button", name="Open navigation").is_visible():
                            failures.append(f"{where}: phone menu button shown on a wide screen")
                        context.close()
            finally:
                browser.close()
    finally:
        server.shutdown()
    return failures


def main() -> int:
    dist = Path(sys.argv[1]).resolve()
    assert (dist / "index.html").is_file(), "Build output has no index.html"
    failures = check(dist)
    total = (len(PHONE_WIDTHS) + 1) * len(PAGES)
    if failures:
        print("FAIL")
        for line in failures:
            print(" -", line)
        return 1
    print(f"PASS: {total} page/width combinations (phones {PHONE_WIDTHS}, control {DESKTOP_WIDTH}px)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
