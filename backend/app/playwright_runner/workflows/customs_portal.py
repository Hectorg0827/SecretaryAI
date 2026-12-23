import logging
from urllib.parse import urlsplit

from app.playwright_runner.workflows.base import BaseWorkflow

log = logging.getLogger(__name__)

_MAX_ROWS = 200
_MAX_CELL = 300

# The table with the most rows, as plain text. Headings come from its first row.
_READ_TABLE = """() => {
  const tables = [...document.querySelectorAll('table')].filter((t) => !t.querySelector('table'));
  const best = tables.sort((a, b) => b.rows.length - a.rows.length)[0];
  return best ? [...best.rows].map((r) => [...r.cells].map((c) => c.innerText.trim())) : [];
}"""


class CustomsPortalWorkflow(BaseWorkflow):
    name = "customs_portal"
    requires_auth = True

    async def run(self, page, params: dict) -> dict:
        await page.goto(params["portal_url"], wait_until="domcontentloaded")
        await self.settle(page)
        await self._require_safe_page(page)
        await self.login(page, params.get("username", ""), params.get("password", ""))
        await self._require_safe_page(page)
        # Still asking for a password means the sign-in was not accepted.
        if await page.query_selector("input[type='password']:visible"):
            return {"shipments": [], "signed_in": False, "source": "playwright"}

        table = await page.evaluate(_READ_TABLE)
        headers = [h or f"Column {i + 1}" for i, h in enumerate(table[0])] if table else []
        shipments = [dict(zip(headers, [str(c)[:_MAX_CELL] for c in cells]))
                     for cells in table[1:_MAX_ROWS + 1] if any(cells)]
        log.info("CustomsPortalWorkflow: read %d rows", len(shipments))
        return {"shipments": shipments, "signed_in": True, "source": "playwright"}

    async def _require_safe_page(self, page) -> None:
        """A redirect is not seen by the request guard, so check where the browser ended up."""
        if urlsplit(page.url).scheme != "https":
            raise RuntimeError("The portal did not stay on a secure page")
        if self.submit_guard and not await self.submit_guard.may_contact(page.url):
            raise RuntimeError("The portal moved to an address that is not public")
