"""Sales Desk order channel: validation, exact by-channel sums, unassigned
bucket, rep scoping and tenant isolation. Nothing touches a network."""
from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

import pytest

from app.intelligence.sales_ops import order_queue as oq

from .test_api import A, B, ORDER, auth, env  # noqa: F401  (pytest fixture re-use)

MIGRATIONS = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
SQL = (MIGRATIONS / "20261222170000_sales_order_channel.sql").read_text()


def _line(qty, price):
    return {"sku": "S", "qty": qty, "unit_price": price}


# ── pure engine ───────────────────────────────────────────────────────────────

def test_channel_value_accepts_known_and_refuses_unknown():
    for c in oq.CHANNELS:
        assert oq.channel_value(c) == c
    assert oq.channel_value(None) is None and oq.channel_value("") is None
    for bad in ("On_Premise", "wholesale", "ecommerce ", 3, ["export"]):
        with pytest.raises(oq.OrderQueueError):
            oq.channel_value(bad)
    order = oq.structured_order("phone", "x", {**ORDER, "channel": "export"})
    assert order.as_row()["channel"] == "export"
    # No channel: the column is not written at all (stays NULL = unassigned).
    assert "channel" not in oq.structured_order("phone", "y", ORDER).as_row()
    with pytest.raises(oq.OrderQueueError):
        oq.structured_order("phone", "z", {**ORDER, "channel": "bogus"})


def test_summary_is_exact_decimal_to_the_cent():
    # 0.1 x 3 lines: a float sum would give 0.30000000000000004.
    orders = [{"status": "new", "channel": "retail_chain",
               "lines": [_line("1", "0.10"), _line("1", "0.10"), _line("1", "0.10")]},
              # 1.5 x 3.33 = 4.995 and 1.5 x 3.33 = 4.995 -> 9.99 exactly (summed before rounding).
              {"status": "checked", "channel": "on_premise",
               "lines": [_line("1.5", "3.33"), _line("1.5", "3.33")]},
              {"status": "approved", "channel": "on_premise", "lines": [_line("3", "19.99")]}]
    s = oq.channel_summary(orders)
    rows = {r["channel"]: r for r in s["channels"]}
    assert rows["retail_chain"]["value"] == "0.30"
    assert rows["on_premise"]["value"] == "69.96"          # 9.99 + 59.97
    assert rows["on_premise"]["orders"] == 2 and rows["on_premise"]["cases"] == "6"
    assert s["total_value"] == "70.26"
    assert Decimal(rows["retail_chain"]["value"]) + Decimal(rows["on_premise"]["value"]) == Decimal(s["total_value"])
    assert [r["channel"] for r in s["channels"]] == ["on_premise", "retail_chain"]   # fixed channel order
    assert rows["on_premise"]["share_pct"] == "99.6" and rows["retail_chain"]["share_pct"] == "0.4"
    assert s["value_complete"] is True
    _reconciles(s)


def test_summary_rounds_half_up_once_per_bucket():
    s = oq.channel_summary([{"status": "new", "channel": "export", "lines": [_line("1", "0.005")]},
                            {"status": "new", "channel": "export", "lines": [_line("1", "0.005")]}])
    # Rounded once on the exact 0.010 total, not per line (which would give 0.02).
    assert s["channels"][0]["value"] == "0.01"
    _reconciles(s)


def _reconciles(summary):
    total = sum((Decimal(r["value"]) for r in summary["channels"]), Decimal("0"))
    assert total == Decimal(summary["total_value"]), summary


def test_total_is_sum_of_rounded_channel_rows():
    # Each channel is 0.5 x $0.01 = $0.005 -> $0.01 per row. The total must be
    # $0.02 (what the table shows), not $0.01 rounded from the raw $0.010.
    s = oq.channel_summary([{"status": "new", "channel": "export", "lines": [_line("0.5", "0.01")]},
                            {"status": "new", "channel": "other", "lines": [_line("0.5", "0.01")]}])
    assert [r["value"] for r in s["channels"]] == ["0.01", "0.01"]
    assert s["total_value"] == "0.02"
    assert [r["share_pct"] for r in s["channels"]] == ["50.0", "50.0"]
    _reconciles(s)


def test_unassigned_bucket_unpriced_lines_and_excluded_statuses():
    s = oq.channel_summary([
        {"status": "new", "channel": None, "lines": [_line("2", "10.00")]},
        {"status": "new", "lines": [_line("1", None)]},                     # legacy row, no channel key
        {"status": "new", "channel": "not-a-channel", "lines": [_line("1", "1.00")]},
        {"status": "cancelled", "channel": "export", "lines": [_line("100", "100.00")]},
        {"status": "needs_review", "channel": "export", "lines": [_line("100", "100.00")]},
    ])
    assert [r["channel"] for r in s["channels"]] == ["unassigned"]
    u = s["channels"][0]
    assert u["orders"] == 3 and u["value"] == "21.00" and u["unpriced_lines"] == 1
    assert u["value_complete"] is False and s["value_complete"] is False
    assert s["excluded_orders"] == 2 and s["total_orders"] == 3
    _reconciles(s)


def test_empty_summary_has_no_made_up_rows():
    s = oq.channel_summary([])
    assert s["channels"] == [] and s["total_value"] == "0.00" and s["value_complete"] is True
    _reconciles(s)


# ── API ───────────────────────────────────────────────────────────────────────

def _add(client, ref, channel=..., role="back_office", company=A, **extra):
    body = {**ORDER, "source_ref": ref, **extra}
    if channel is not ...:
        body["channel"] = channel
    return client.post("/api/sales-ops/orders", json=body, headers=auth(role, company=company))


def test_create_accepts_valid_channel_and_rejects_invalid(env):  # noqa: F811
    client, db, _ = env
    r = _add(client, "c-1", "off_premise")
    assert r.status_code == 200 and r.json()["channel"] == "off_premise"
    assert _add(client, "c-2", "Off Premise").status_code == 422
    assert _add(client, "c-3", "drop_ship").status_code == 422
    r = _add(client, "c-4")
    assert r.status_code == 200 and "channel" not in r.json()
    assert len(db.tables["order_queue"]) == 2


def test_set_and_clear_channel_and_rep_scoping(env):  # noqa: F811
    client, db, _ = env
    oid = _add(client, "s-1").json()["id"]
    url = f"/api/sales-ops/orders/{oid}/channel"
    r = client.post(url, json={"channel": "ecommerce"}, headers=auth("back_office"))
    assert r.status_code == 200 and r.json()["channel"] == "ecommerce" and r.json()["status"] == "new"
    assert client.post(url, json={"channel": "nope"}, headers=auth("back_office")).status_code == 422
    assert client.post(url, json={}, headers=auth("back_office")).status_code == 422
    assert client.post(url, json={"channel": None}, headers=auth("back_office")).json()["channel"] is None
    # A rep cannot touch an order not assigned to them; another company cannot see it at all.
    assert client.post(url, json={"channel": "export"}, headers=auth("sales_rep")).status_code == 404
    assert client.post(url, json={"channel": "export"}, headers=auth("manager", company=B)).status_code == 404
    assert client.post(url, json={"channel": "export"}, headers=auth("viewer")).status_code == 403
    assert db.tables["order_queue"][0]["channel"] is None
    mine = client.post("/api/sales-ops/orders", headers=auth("sales_rep"),
                       json={**ORDER, "source": "rep", "source_ref": "r-9", "channel": "on_premise"}).json()
    r = client.post(f"/api/sales-ops/orders/{mine['id']}/channel", json={"channel": "retail_chain"},
                    headers=auth("sales_rep"))
    assert r.status_code == 200 and r.json()["channel"] == "retail_chain"


def test_confirm_can_set_channel(env):  # noqa: F811
    client, db, adapter = env
    oid = client.post("/api/sales-ops/orders", headers=auth("sales_rep"), json={**ORDER, "source": "rep", "source_ref": "m-9"}).json()["id"]
    body = {"account_ref": "c1", "ship_state": "NY", "lines": [{"sku": "W1", "qty": "5"}], "channel": "export"}
    assert client.post(f"/api/sales-ops/orders/{oid}/confirm", json={**body, "channel": "x"},
                       headers=auth("back_office")).status_code == 422
    r = client.post(f"/api/sales-ops/orders/{oid}/confirm", json=body, headers=auth("back_office"))
    assert r.status_code == 200 and r.json()["channel"] == "export" and r.json()["status"] == "new"


def test_by_channel_summary_api_math_unassigned_and_tenant_isolation(env):  # noqa: F811
    client, db, _ = env
    _add(client, "a-1", "on_premise", lines=[_line("3", "0.10"), _line("1.5", "3.33")])
    _add(client, "a-2", "on_premise", lines=[_line("1.5", "3.33")])
    _add(client, "a-3", lines=[_line("2", "12.50")])                           # unassigned
    cancelled = _add(client, "a-4", "export").json()["id"]
    client.post(f"/api/sales-ops/orders/{cancelled}/status", json={"status": "cancelled"}, headers=auth("manager"))
    # Tenant B has a big order in the same channel: it must never leak into A's totals.
    assert _add(client, "b-1", "on_premise", role="manager", company=B,
                lines=[_line("1000", "999.99")]).status_code == 200

    r = client.get("/api/sales-ops/orders/by-channel", headers=auth("manager"))
    assert r.status_code == 200, r.text
    body = r.json()
    rows = {row["channel"]: row for row in body["channels"]}
    assert set(rows) == {"on_premise", "unassigned"}
    assert rows["on_premise"]["value"] == "10.29"         # 0.30 + 4.995 + 4.995, rounded once
    assert rows["on_premise"]["orders"] == 2
    assert rows["unassigned"]["value"] == "25.00"
    assert body["total_value"] == "35.29" and body["excluded_orders"] == 1
    assert body["scope"] == "all_orders" and body["source_system"] == "order_queue"
    _reconciles(body)

    b = client.get("/api/sales-ops/orders/by-channel", headers=auth("manager", company=B)).json()
    assert b["total_value"] == "999990.00" and [x["channel"] for x in b["channels"]] == ["on_premise"]

    # A rep sees only orders assigned to them.
    sent = client.post("/api/sales-ops/orders", headers=auth("sales_rep"),
                       json={**ORDER, "source": "rep", "source_ref": "r-1", "channel": "ecommerce"}).json()
    client.post(f"/api/sales-ops/orders/{sent['id']}/confirm", headers=auth("back_office"),
                json={"account_ref": "c1", "ship_state": "NY", "lines": ORDER["lines"]})
    rep = client.get("/api/sales-ops/orders/by-channel", headers=auth("sales_rep")).json()
    assert rep["scope"] == "own_orders" and [x["channel"] for x in rep["channels"]] == ["ecommerce"]
    assert rep["total_value"] == "25.00"
    assert client.get("/api/sales-ops/orders/by-channel", headers=auth("viewer")).status_code == 403


def test_by_channel_period_filter_validation_and_outage(env):  # noqa: F811
    client, db, _ = env
    _add(client, "p-1", "export")
    db.tables["order_queue"][0]["created_at"] = "2026-11-15T10:00:00+00:00"
    q = "/api/sales-ops/orders/by-channel"
    inside = client.get(q, params={"start": "2026-11-15", "end": "2026-11-15"}, headers=auth("manager")).json()
    assert inside["total_orders"] == 1 and inside["period"] == {"start": "2026-11-15", "end": "2026-11-15"}
    outside = client.get(q, params={"start": "2026-11-16"}, headers=auth("manager")).json()
    assert outside["channels"] == [] and outside["total_value"] == "0.00"
    assert client.get(q, params={"start": "2026-11-16", "end": "2026-11-15"},
                      headers=auth("manager")).status_code == 422
    db.fail.add("order_queue")
    assert client.get(q, headers=auth("manager")).status_code == 503


def test_by_channel_pages_through_every_order(env, monkeypatch):  # noqa: F811
    from app.api.sales_ops import orders as orders_api
    client, db, _ = env
    monkeypatch.setattr(orders_api, "SUMMARY_PAGE", 2)
    for i in range(5):
        _add(client, f"pg-{i}", "export", lines=[_line("1", "1.01")])
    r = client.get("/api/sales-ops/orders/by-channel", headers=auth("manager")).json()
    assert r["total_orders"] == 5 and r["total_value"] == "5.05"
    _reconciles(r)
    monkeypatch.setattr(orders_api, "SUMMARY_MAX_PAGES", 2)
    # More orders than the cap: refuse rather than report a silently partial total.
    assert client.get("/api/sales-ops/orders/by-channel", headers=auth("manager")).status_code == 422


# ── migration (static) ────────────────────────────────────────────────────────

def test_channel_migration_is_additive_and_matches_engine():
    upper = SQL.upper()
    for forbidden in ("DROP ", "DELETE ", "TRUNCATE", "UPDATE ", "GRANT ", "NOT NULL"):
        assert forbidden not in upper.replace("NOT EXISTS", ""), forbidden
    assert "ADD COLUMN IF NOT EXISTS channel text;" in SQL
    allowed = re.search(r"channel IN \(\s*([^)]*)\)", SQL).group(1)
    assert tuple(re.findall(r"'([a-z_]+)'", allowed)) == oq.CHANNELS
    assert "CREATE INDEX IF NOT EXISTS idx_order_queue_channel" in SQL
    later = sorted(p.name for p in MIGRATIONS.glob("*.sql"))
    assert later.index("20261222170000_sales_order_channel.sql") > later.index("20261221080000_sales_ops.sql")


def test_validate_schema_applies_channel_migration_twice():
    script = (Path(__file__).resolve().parents[3] / "scripts" / "validate_schema.sh").read_text()
    sales = script.index("20261221080000_sales_ops.sql")
    first = script.index("20261222170000_sales_order_channel.sql")
    assert sales < first
    assert script.count("20261222170000_sales_order_channel.sql") == 2
    assert "scripts/test_sales_order_channel.sql" in script
