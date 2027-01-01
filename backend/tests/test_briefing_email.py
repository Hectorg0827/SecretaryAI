"""The morning email: this year against last year, and nothing invented."""
from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from app.scheduler import briefing_figures as figures_module
from app.scheduler.briefing_email import briefing_html
from app.scheduler.briefing_figures import read_briefing_figures, sales_sentence
from app.intelligence.net_sales import SalesDocument

TODAY = date(2027, 1, 1)


def _doc(day, amount):
    return SalesDocument(day=day, customer_id="c", customer_name="C", amount=D(amount), is_order=True)


def _invoice(customer, balance, due, status="open"):
    return SimpleNamespace(qb_id=f"{customer}-{balance}", customer_id=customer, customer_name=customer, balance=D(balance),
                           due_date=due, status=status, exchange_rate=None)


def _adapter(invoices):
    async def read():
        return invoices
    return SimpleNamespace(get_open_invoice_summaries=read)


@pytest.fixture
def sales(monkeypatch):
    docs = [_doc(date(2026, 12, 31), "150.10"), _doc(date(2025, 12, 31), "100"), _doc(date(2026, 7, 1), "80"),
            _doc(date(2025, 7, 1), "100"), _doc(date(2027, 1, 1), "9999")]

    async def read(_adapter, start, end):
        return [d for d in docs if start <= d.day <= end]
    monkeypatch.setattr(figures_module, "read_sales_documents", read)


@pytest.mark.asyncio
async def test_compares_full_days_and_months_with_last_year(sales):
    found = await read_briefing_figures(_adapter([]), TODAY)
    last_30 = found["sales"]["last_30"]
    assert (last_30["sales"], last_30["last_year"], last_30["change_pct"]) == (D("150.10"), D("100"), "50.1")
    months = found["sales"]["months"]
    assert [m["start"].month for m in months] == [7, 8, 9, 10, 11, 12]
    assert months[0]["change_pct"] == "-20.0" and months[1]["change_pct"] is None
    assert "$150.10" in sales_sentence(found) and "+50.1%" in sales_sentence(found)


@pytest.mark.asyncio
async def test_overdue_adds_up_by_customer_largest_first(sales):
    found = (await read_briefing_figures(_adapter([
        _invoice("A", "10", date(2026, 12, 1)), _invoice("B", "70.25", date(2026, 12, 30)),
        _invoice("A", "20", date(2026, 11, 2)), _invoice("C", "500", TODAY),
        _invoice("D", "500", date(2026, 1, 1), "void")]), TODAY))["overdue"]
    assert (found["amount"], found["invoices"], found["customers"]) == (D("100.25"), 3, 2)
    assert [(r["name"], r["days"]) for r in found["top"]] == [("B", 2), ("A", 60)]


@pytest.mark.asyncio
async def test_unreadable_sources_are_left_out_not_zero(monkeypatch):
    async def down(*_):
        raise RuntimeError("down")
    monkeypatch.setattr(figures_module, "read_sales_documents", down)
    found = await read_briefing_figures(SimpleNamespace(get_open_invoice_summaries=down), TODAY)
    assert found["sales"] is None and found["overdue"] is None and sales_sentence(found) is None
    page = briefing_html("All good", figures=found)
    assert "$" not in page and "Overdue" not in page and "All good" in page


def test_bold_is_shown_and_names_cannot_become_html():
    page = briefing_html("1. **Restock** <script>x</script>", company_name="<b>Co</b>",
                         inventory_alerts=[{"product_name": "<img src=x>", "stock_status": "low", "weeks_remaining": None}])
    assert "font-family:-apple-system,Segoe UI,Roboto" in page  # a quote here would end the style
    assert "**" not in page and ">Restock</strong>" in page
    assert "<script" not in page and "<img" not in page and "<b>Co" not in page


def test_stock_text_is_dropped_only_when_the_chart_shows_every_product():
    text = "## Top 3 Priorities\n1. Call\n## Critical Inventory Alerts\n- P0 Rum text\n- 2 products have a count below zero\n## Health\nFine"
    alerts = [{"product_name": f"P{i}", "stock_status": "critical", "weeks_remaining": 1.5} for i in range(9)]
    few, many = briefing_html(text, inventory_alerts=alerts[:2]), briefing_html(text, inventory_alerts=alerts)
    assert "Rum text" not in few and "Fine" in few and "P1" in few
    assert "count below zero" in few and "Critical Inventory Alerts" in few
    assert "Rum text" in many and "And 1 more" in many
    assert "Rum text" in briefing_html(text)


@pytest.mark.asyncio
async def test_spanish_and_size_limit(sales):
    found = await read_briefing_figures(_adapter([_invoice("A", "10", date(2026, 12, 1))]), TODAY)
    page = briefing_html("Hola", "Spanish", figures=found, inventory_alerts=[], app_url="https://x.test")
    assert "Buenos días" in page and "viernes, 1 ene 2027" in page and "Good morning" not in page
    # Gmail cuts off messages above about 102 KB.
    assert len(page.encode()) < 60_000


@pytest.mark.asyncio
async def test_february_keeps_the_leap_day(monkeypatch):
    docs = [_doc(date(2028, 2, 29), "40"), _doc(date(2028, 2, 1), "10"), _doc(date(2029, 2, 1), "100")]

    async def read(_adapter, start, end):
        return [d for d in docs if start <= d.day <= end]
    monkeypatch.setattr(figures_module, "read_sales_documents", read)
    found = await read_briefing_figures(_adapter([]), date(2029, 3, 1))
    assert found["sales"]["months"][-1]["last_year"] == D("50")


@pytest.mark.asyncio
async def test_invoices_without_a_customer_are_not_joined(sales):
    rows = [_invoice(None, "10", date(2026, 12, 1)), _invoice(None, "20", date(2026, 12, 1))]
    assert (await read_briefing_figures(_adapter(rows), TODAY))["overdue"]["customers"] == 2
