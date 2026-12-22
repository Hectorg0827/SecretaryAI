"""Monthly pricing health report from integrity findings."""
from datetime import date

from app.intelligence.pricing.health_report import (
    briefing_text, build_health_report, month_end, months_back,
)
from app.intelligence.pricing.integrity import IntegritySettings, check_pricing_integrity

from test_pricing_integrity_engine import CATALOG, SETTINGS, TODAY, book, invoice, line


def _result(invoices, settings=SETTINGS):
    return check_pricing_integrity(invoices=invoices, catalog=CATALOG, price_book=[book()], specials=[],
                                   settings=settings, bottles_per_case={}, today=TODAY)


def test_month_helpers():
    assert month_end(date(2024, 2, 1)) == date(2024, 2, 29)
    assert months_back(date(2026, 1, 15), 3) == [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1)]


def test_report_has_trend_owner_breakdown_and_top_fixes():
    invoices = [
        invoice("O1", "c1", [line(amount="950")], day=date(2026, 10, 5), rep="Ana"),
        invoice("N1", "c1", [line(amount="900")], day=date(2026, 11, 3), rep="Ana"),
        invoice("N2", "c2", [line(amount="980")], day=date(2026, 11, 9), rep="Ben"),
        invoice("N3", "c1", [line(amount="900")], day=date(2026, 11, 20), rep="Ana"),
    ]
    report = build_health_report(_result(invoices), report_month=date(2026, 11, 1), trend_months=3)
    assert report["report_month"] == "2026-11"
    assert report["giveaway_needing_action"] == "220.00"
    assert [t["giveaway_needing_action"] for t in report["trend"]] == ["0.00", "50.00", "220.00"]
    assert report["direction"] == "worse"
    assert report["change_vs_previous_month_pct"] == "340.0"
    assert report["by_rep"][0]["name"] == "Ana" and report["by_rep"][0]["giveaway"] == "200.00"
    fix = report["top_fixes"][0]
    assert fix["giveaway"] == "200.00" and fix["lines"] == 2 and fix["requires_human_approval"] is True
    assert "Cust c1" in fix["action"]
    assert report["price_changes_applied"] is False
    text = briefing_text(report)
    assert "$220.00" in text and "Needs human approval" in text


def test_briefing_says_settings_needed_instead_of_inventing_numbers():
    report = build_health_report(_result([invoice("N1", "c1", [line()])], settings=IntegritySettings()),
                                 report_month=date(2026, 12, 1))
    text = briefing_text(report)
    assert "settings needed" in text and "$" not in text
    assert briefing_text({}) == ""
