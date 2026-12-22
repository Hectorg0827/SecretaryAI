"""Ocean container tracking: provider adapters (httpx mocked), poller, ETA alerts."""
import json
from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from app.intelligence.wholesale_distribution.logistics.journey import (
    LogisticsEvent, ShipmentLedger, SourceType,
)
from app.intelligence.wholesale_distribution.logistics.vessel_tracking import (
    Terminal49Provider, TrackingProviderError, TrackingSnapshot, VesselTrackingPoller,
    VizionProvider, get_configured_provider, snapshot_to_events, tracking_enabled,
)

CID = "11111111-1111-4111-8111-111111111111"


def _client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


# ── Terminal49 ───────────────────────────────────────────────────────────────

def test_terminal49_subscribe_and_fetch():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        assert req.headers["Authorization"] == "Token t49-key"
        if req.method == "POST" and req.url.path == "/v2/tracking_requests":
            body = json.loads(req.content)
            assert body["data"]["attributes"] == {
                "request_type": "bill_of_lading", "request_number": "MAEU123", "scac": "MAEU"}
            return httpx.Response(201, json={"data": {"id": "tr-1", "type": "tracking_request"}})
        if req.url.path == "/v2/tracking_requests/tr-1":
            return httpx.Response(200, json={"data": {"id": "tr-1", "relationships": {
                "tracked_object": {"data": {"id": "shp-9", "type": "shipment"}}}}})
        if req.url.path == "/v2/shipments/shp-9":
            assert req.url.params["include"] == "containers"
            return httpx.Response(200, json={
                "data": {"id": "shp-9", "attributes": {
                    "pod_eta_at": "2027-01-10T08:00:00Z", "pod_ata_at": None,
                    "pod_vessel_name": "MAERSK TEST", "pod_voyage_number": "301W",
                    "port_of_discharge_name": "Newark"}},
                "included": [{"type": "container", "attributes": {"pickup_lfd": "2027-01-15"}},
                             {"type": "container", "attributes": {"pickup_lfd": "2027-01-14"}}]})
        return httpx.Response(500)

    p = Terminal49Provider("t49-key", client=_client(handler))
    ref = p.subscribe(container_number="", bol_number="MAEU123", carrier_scac="maeu")
    assert ref == "tr:tr-1"
    snap = p.fetch(ref)
    assert snap.provider_ref == "shp:shp-9"
    assert snap.eta_destination_port == date(2027, 1, 10)
    assert snap.actual_arrival is None
    assert snap.last_free_day == date(2027, 1, 14)
    assert snap.vessel_name == "MAERSK TEST"


def test_terminal49_pending_carrier_returns_none():
    def handler(req):
        return httpx.Response(200, json={"data": {"id": "tr-1", "relationships": {"tracked_object": {"data": None}}}})
    assert Terminal49Provider("k", client=_client(handler)).fetch("tr:tr-1") is None


def test_terminal49_requires_scac_and_identifier():
    p = Terminal49Provider("k", client=_client(lambda r: httpx.Response(500)))
    with pytest.raises(TrackingProviderError):
        p.subscribe(container_number="MSCU1234567", bol_number="", carrier_scac="")
    with pytest.raises(TrackingProviderError):
        p.subscribe(container_number="bad", bol_number="", carrier_scac="MSCU")


@pytest.mark.parametrize("response", [
    httpx.Response(401, json={"errors": ["bad key k-secret"]}),
    httpx.Response(200, content=b"<html>"),
])
def test_terminal49_errors_do_not_leak_body(response):
    p = Terminal49Provider("k-secret", client=_client(lambda r: response))
    with pytest.raises(TrackingProviderError) as exc:
        p.fetch("shp:1")
    assert "k-secret" not in str(exc.value)


def test_network_failure_is_provider_error():
    def boom(req):
        raise httpx.ConnectError("down")
    with pytest.raises(TrackingProviderError):
        Terminal49Provider("k", client=_client(boom)).fetch("shp:1")


def test_missing_key_refused():
    with pytest.raises(ValueError):
        Terminal49Provider("")


# ── Vizion ───────────────────────────────────────────────────────────────────

def test_vizion_subscribe_and_fetch_estimated_and_actual():
    def handler(req):
        assert req.headers["X-API-Key"] == "viz"
        if req.method == "POST":
            assert json.loads(req.content) == {"container_id": "MSCU1234567", "carrier_code": "MSCU"}
            return httpx.Response(200, json={"id": "ref-77"})
        assert req.url.path == "/references/ref-77/updates"
        return httpx.Response(200, json=[{"payload": {"events": [
            {"description": "Vessel departure", "timestamp": "2026-12-01T00:00:00Z"},
            {"description": "Vessel arrival", "event_code": "VA", "estimated": True,
             "timestamp": "2027-01-12T00:00:00Z", "vessel": {"name": "MSC ANNA"},
             "location": {"name": "Port of Houston"}},
        ]}}])

    p = VizionProvider("viz", client=_client(handler))
    ref = p.subscribe(container_number="mscu 1234567", bol_number="", carrier_scac="mscu")
    assert ref == "ref-77"
    snap = p.fetch(ref)
    assert snap.eta_destination_port == date(2027, 1, 12)
    assert snap.actual_arrival is None
    assert snap.vessel_name == "MSC ANNA"
    assert snap.destination_port == "Port of Houston"


def test_vizion_no_updates_is_none():
    p = VizionProvider("viz", client=_client(lambda r: httpx.Response(200, json=[])))
    assert p.fetch("ref-1") is None


# ── Config / flags ───────────────────────────────────────────────────────────

def _settings(**kw):
    base = dict(logistics_enabled=True, vessel_tracking_enabled=True,
                vessel_tracking_provider="terminal49", terminal49_api_key="k", vizion_api_key="")
    base.update(kw)
    return SimpleNamespace(**base)


def test_flags_default_off_in_real_settings():
    from app.config import Settings
    fields = Settings.model_fields
    assert fields["vessel_tracking_enabled"].default is False
    assert fields["logistics_enabled"].default is False  # owner decides when to turn it on
    assert fields["terminal49_api_key"].default == "" and fields["vizion_api_key"].default == ""


@pytest.mark.parametrize("kw", [
    {"logistics_enabled": False}, {"vessel_tracking_enabled": False},
    {"terminal49_api_key": ""}, {"vessel_tracking_provider": "unknown"},
])
def test_provider_requires_both_flags_and_key(kw):
    assert get_configured_provider(_settings(**kw)) is None


def test_provider_selection():
    assert isinstance(get_configured_provider(_settings()), Terminal49Provider)
    assert isinstance(get_configured_provider(_settings(vessel_tracking_provider="vizion", vizion_api_key="v")),
                      VizionProvider)
    assert tracking_enabled(_settings())


# ── Ledger mapping + poller ──────────────────────────────────────────────────

def test_snapshot_events_are_carrier_sourced_and_change_only():
    snap = TrackingSnapshot("terminal49", "shp:1", eta_destination_port=date(2027, 1, 10))
    assert snapshot_to_events(CID, "S1", snap, date(2027, 1, 10)) == []
    evs = snapshot_to_events(CID, "S1", snap, date(2027, 1, 5))
    assert [e.kind for e in evs] == ["eta"]
    assert evs[0].source == SourceType.CARRIER_API
    assert evs[0].payload["previous_eta"] == "2027-01-05"


class _Res:
    def __init__(self, data):
        self.data = data


class _Table:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.op, self.payload = db, name, {}, "select", None

    def select(self, *_):
        return self

    def insert(self, row):
        self.op, self.payload = "insert", row
        return self

    def update(self, changes):
        self.op, self.payload = "update", changes
        return self

    def eq(self, k, v):
        self.filters[k] = v
        return self

    def execute(self):
        rows = self.db.rows
        if self.op == "insert":
            row = dict(self.payload, subscription_id=f"sub-{len(rows) + 1}", provider_ref="", last_eta=None)
            rows.append(row)
            return _Res([row])
        match = [r for r in rows if all(str(r.get(k)) == str(v) for k, v in self.filters.items())]
        if self.op == "update":
            for r in match:
                r.update(self.payload)
        return _Res(match)


class _DB:
    def __init__(self):
        self.rows = []

    def table(self, name):
        assert name == "vessel_tracking_subscriptions"
        return _Table(self, name)


class _FakeProvider:
    name = "terminal49"

    def __init__(self, etas):
        self.etas = list(etas)
        self.subscribed = []

    def subscribe(self, **kw):
        self.subscribed.append(kw)
        return "tr:1"

    def fetch(self, ref):
        eta = self.etas.pop(0)
        if isinstance(eta, Exception):
            raise eta
        return TrackingSnapshot("terminal49", "shp:1", eta_destination_port=eta)


def _ledger():
    led = ShipmentLedger(CID)
    led.ingest(LogisticsEvent(company_id=CID, shipment_id="SHP-1", kind="shipment_created",
                              source=SourceType.ERP, payload={
                                  "mode": "ocean", "carrier": "MAEU", "container_numbers": ["MAEU1234567"],
                                  "lines": [{"sku": "RIOJA", "qty_cases": 800}]}))
    return led


def test_poller_end_to_end_eta_change_alerts():
    db, led = _DB(), _ledger()
    provider = _FakeProvider([date(2027, 1, 10), date(2027, 1, 10), date(2027, 1, 18)])

    def ingest(_db, company_id, events):
        return [led.ingest(e).to_dict() for e in events]

    poller = VesselTrackingPoller(db, provider, ingest)
    assert poller.sync_subscriptions(CID, led.shipments()) == 1
    assert poller.sync_subscriptions(CID, led.shipments()) == 0  # idempotent
    assert provider.subscribed == [] and db.rows[0]["carrier_scac"] == "MAEU"

    first = poller.poll_company(CID)
    assert first.subscribed == 1 and first.events_applied == 1
    assert first.alerts == []  # first ETA is not a change
    assert led.get("SHP-1").current_eta().eta == "2027-01-10"

    second = poller.poll_company(CID)
    assert second.events_applied == 0 and second.alerts == []

    third = poller.poll_company(CID)
    assert len(third.alerts) == 1
    alert = third.alerts[0]
    assert alert.delay_days == 8 and alert.severity == "critical"
    assert "2027-01-10" in alert.message and "2027-01-18" in alert.message
    assert led.get("SHP-1").current_eta().eta == "2027-01-18"
    assert led.get("SHP-1").eta_delay_days() == 8


def test_poller_ledger_failure_keeps_last_eta_for_retry():
    db, led = _DB(), _ledger()
    poller = VesselTrackingPoller(db, _FakeProvider([date(2027, 1, 10)]),
                                  lambda *_: [{"applied": False}])
    poller.sync_subscriptions(CID, led.shipments())
    r = poller.poll_company(CID)
    assert r.errors == 1
    assert db.rows[0]["last_eta"] is None
    assert db.rows[0]["last_error"] == "ledger_write_incomplete"


def test_poller_provider_error_recorded_not_raised():
    db, led = _DB(), _ledger()
    poller = VesselTrackingPoller(db, _FakeProvider([TrackingProviderError("HTTP 503")]), lambda *_: [])
    poller.sync_subscriptions(CID, led.shipments())
    r = poller.poll_company(CID)
    assert r.errors == 1 and "503" in db.rows[0]["last_error"]


def test_task_is_noop_when_disabled():
    from tasks.vessel_tracking import run_vessel_tracking
    assert "skipped" in run_vessel_tracking(object(), _settings(vessel_tracking_enabled=False))


def test_beat_schedule_registers_poll():
    from celery_app import app
    assert app.conf.beat_schedule["vessel-tracking"]["task"] == "tasks.vessel_tracking.poll_all"


def test_provider_adapter_unknown_or_failing_is_unavailable():
    from app.intelligence.wholesale_distribution.logistics.vessel_tracking import ProviderVesselAdapter

    class Failing:
        name = "vizion"

        def fetch(self, ref):
            raise TrackingProviderError("HTTP 500")

    a = ProviderVesselAdapter(Failing(), {"BK-1": "ref-1"})
    assert a.get_eta("BK-1") is None and a.get_eta("OTHER") is None
    assert a.get_position("BK-1")["source"] == "unavailable"


def test_unchanged_last_free_day_duplicate_does_not_block_eta_change_alert():
    """Review 5010028904: a re-sent port_terms event is a duplicate, not a failed write."""
    db, led = _DB(), _ledger()

    class LfdProvider(_FakeProvider):
        def fetch(self, ref):
            eta = self.etas.pop(0)
            return TrackingSnapshot("terminal49", "shp:1", eta_destination_port=eta,
                                    last_free_day=date(2027, 1, 25))

    poller = VesselTrackingPoller(db, LfdProvider([date(2027, 1, 10), date(2027, 1, 15)]),
                                  lambda _db, cid, evs: [led.ingest(e).to_dict() for e in evs])
    poller.sync_subscriptions(CID, led.shipments())
    first = poller.poll_company(CID)
    assert first.errors == 0 and first.events_applied == 2
    second = poller.poll_company(CID)
    assert second.errors == 0
    assert second.events_applied == 1  # only the new ETA; port_terms was a duplicate
    assert [a.delay_days for a in second.alerts] == [5]
    assert db.rows[0]["last_eta"] == "2027-01-15" and db.rows[0]["last_error"] == ""


def test_arrival_with_repeated_events_stops_subscription():
    db, led = _DB(), _ledger()

    class Arrived(_FakeProvider):
        def fetch(self, ref):
            return TrackingSnapshot("terminal49", "shp:1", eta_destination_port=date(2027, 1, 10),
                                    actual_arrival=date(2027, 1, 10), last_free_day=date(2027, 1, 15))

    ingest = lambda _db, cid, evs: [led.ingest(e).to_dict() for e in evs]  # noqa: E731
    poller = VesselTrackingPoller(db, Arrived([]), ingest)
    poller.sync_subscriptions(CID, led.shipments())
    db.rows[0]["status"] = "active"
    # Same events already in the ledger from an earlier, interrupted poll.
    for e in __import__("app.intelligence.wholesale_distribution.logistics.vessel_tracking",
                        fromlist=["snapshot_to_events"]).snapshot_to_events(
            CID, "SHP-1", Arrived([]).fetch("x"), None):
        led.ingest(e)
    r = poller.poll_company(CID)
    assert r.errors == 0 and r.events_applied == 0
    assert db.rows[0]["status"] == "stopped" and db.rows[0]["last_eta"] == "2027-01-10"
