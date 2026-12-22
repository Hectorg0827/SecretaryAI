import logging

from app.playwright_runner.workflows.base import BaseWorkflow

log = logging.getLogger(__name__)


class DistributorPortalWorkflow(BaseWorkflow):
    name = "distributor_portal"
    requires_auth = True

    async def run(self, page, params: dict) -> dict:
        portal_url = params["portal_url"]
        username = params.get("username", "")
        password = params.get("password", "")

        await page.goto(portal_url, wait_until="networkidle")

        if await self.login(page, username, password):
            log.info("DistributorPortalWorkflow: logged in to %s", portal_url)

        # Extract order history table
        orders: list[dict] = []
        rows = await page.query_selector_all("table tr")
        headers: list[str] = []
        for i, row in enumerate(rows):
            cells = await row.query_selector_all("th, td")
            cell_texts = [await c.inner_text() for c in cells]
            if i == 0:
                headers = [t.strip() for t in cell_texts]
            elif cell_texts:
                orders.append(dict(zip(headers, [t.strip() for t in cell_texts])))

        log.info("DistributorPortalWorkflow: extracted %d order rows", len(orders))
        return {"orders": orders, "source": "playwright"}
