"""
Ocean vessel / container tracking (Stage 5 — in transit).

Pluggable provider interface with two adapters:

* ``Terminal49Provider`` — Terminal49 API v2 (JSON:API).
  ``POST /v2/tracking_requests`` registers a B/L, booking or container number
  with the carrier SCAC; ``GET /v2/tracking_requests/{id}`` reveals the tracked
  shipment once the carrier responds; ``GET /v2/shipments/{id}?include=containers``
  returns ``pod_eta_at`` / ``pod_ata_at`` (port of discharge ETA / actual),
  vessel and voyage, and per-container ``pickup_lfd`` (last free day).
  Auth header: ``Authorization: Token <key>``.
* ``VizionProvider`` — Vizion container tracking API.
  ``POST /references`` registers a container (``container_id`` +
  ``carrier_code``) or a bill of lading; ``GET /references/{id}/updates``
  returns normalized update payloads with milestone events.
  Auth header: ``X-API-Key: <key>``.

Both adapters follow the providers' public documentation. They have only been
exercised against mocked HTTP responses in tests; live acceptance with real
keys is NOT RUN and must be done before the owner turns the flag on.

Safety
──────
* Off unless ``VESSEL_TRACKING_ENABLED=true`` *and* ``LOGISTICS_ENABLED=true``
  and the chosen provider's key is set in the environment.
* Provider responses are untrusted data: only dates, short identifiers and
  vessel names are extracted, sizes are capped, nothing is executed or echoed
  into prompts. A response that cannot be parsed produces *no* event — a
  missing answer must never look like tracking data.
* ETAs are written to the append-only ledger as ``carrier_api`` events through
  the server-only ``ingest_integration_events`` entry point. Nothing is sent
  to suppliers or customers; ETA-change alerts go only to the company's own
  devices.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Optional, Protocol

import httpx

from .journey import LogisticsEvent, SourceType

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 15.0
MAX_TEXT = 120
_CONTAINER_RE = re.compile(r"^[A-Z]{4}[0-9]{7}$")
_SCAC_RE = re.compile(r"^[A-Z]{2,4}$")
_REF_RE = re.compile(r"^[A-Za-z0-9._:-]{1,120}$")


class TrackingProviderError(RuntimeError):
    """Provider unreachable, refused the request, or answered nonsense."""


def _clean(value: Any, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(value)).strip()
    return text[:limit]


def _to_date(value: Any) -> Optional[date]:
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")[:32]).date()
    except ValueError:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None


def normalize_container(number: str) -> str:
    n = re.sub(r"[\s-]", "", (number or "")).upper()
    return n if _CONTAINER_RE.match(n) else ""


@dataclass(frozen=True)
class TrackingSnapshot:
    provider: str
    provider_ref: str
    eta_destination_port: Optional[date] = None
    actual_arrival: Optional[date] = None
    last_free_day: Optional[date] = None
    vessel_name: str = ""
    voyage_number: str = ""
    destination_port: str = ""

    def to_dict(self) -> dict:
        return {
            "provider": self.provider,
            "provider_ref": self.provider_ref,
            "eta_destination_port": self.eta_destination_port.isoformat() if self.eta_destination_port else None,
            "actual_arrival": self.actual_arrival.isoformat() if self.actual_arrival else None,
            "last_free_day": self.last_free_day.isoformat() if self.last_free_day else None,
            "vessel_name": self.vessel_name,
            "voyage_number": self.voyage_number,
            "destination_port": self.destination_port,
        }


class VesselTrackingProvider(Protocol):
    name: str

    def subscribe(self, *, container_number: str, bol_number: str, carrier_scac: str) -> str:
        """Register the shipment with the provider; return its reference id."""

    def fetch(self, provider_ref: str) -> Optional[TrackingSnapshot]:
        """Latest snapshot, or None when the provider has no data yet."""


class _HttpProvider:
    name = ""
    base_url = ""

    def __init__(self, api_key: str, client: Optional[httpx.Client] = None,
                 base_url: Optional[str] = None):
        if not api_key:
            raise ValueError(f"{self.name} API key is not configured")
        self._key = api_key
        self._client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
        if base_url:
            self.base_url = base_url.rstrip("/")

    def _headers(self) -> dict:  # pragma: no cover - overridden
        raise NotImplementedError

    def _request(self, method: str, path: str, **kwargs) -> Any:
        try:
            response = self._client.request(
                method, f"{self.base_url}{path}", headers=self._headers(),
                timeout=TIMEOUT_SECONDS, **kwargs,
            )
        except httpx.HTTPError as exc:
            raise TrackingProviderError(f"{self.name} unreachable ({type(exc).__name__})") from None
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            # Never log the body: it can echo request identifiers or keys.
            raise TrackingProviderError(f"{self.name} returned HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError:
            raise TrackingProviderError(f"{self.name} returned non-JSON") from None


class Terminal49Provider(_HttpProvider):
    name = "terminal49"
    base_url = "https://api.terminal49.com/v2"

    def _headers(self) -> dict:
        return {"Authorization": f"Token {self._key}", "Content-Type": "application/vnd.api+json",
                "Accept": "application/vnd.api+json"}

    def subscribe(self, *, container_number: str, bol_number: str, carrier_scac: str) -> str:
        scac = (carrier_scac or "").upper()
        if not _SCAC_RE.match(scac):
            raise TrackingProviderError("Terminal49 needs the carrier SCAC code")
        if bol_number:
            request_type, number = "bill_of_lading", _clean(bol_number, 40)
        elif normalize_container(container_number):
            request_type, number = "container", normalize_container(container_number)
        else:
            raise TrackingProviderError("A B/L or valid container number is required")
        body = {"data": {"type": "tracking_request", "attributes": {
            "request_type": request_type, "request_number": number, "scac": scac}}}
        data = self._request("POST", "/tracking_requests", json=body)
        ref = _clean(((data or {}).get("data") or {}).get("id"))
        if not _REF_RE.match(ref):
            raise TrackingProviderError("Terminal49 did not return a tracking request id")
        return f"tr:{ref}"

    def fetch(self, provider_ref: str) -> Optional[TrackingSnapshot]:
        if not provider_ref.startswith(("tr:", "shp:")):
            raise TrackingProviderError("Unknown Terminal49 reference")
        shipment_id = provider_ref[4:] if provider_ref.startswith("shp:") else ""
        if provider_ref.startswith("tr:"):
            tr = self._request("GET", f"/tracking_requests/{provider_ref[3:]}")
            obj = ((((tr or {}).get("data") or {}).get("relationships") or {})
                   .get("tracked_object") or {}).get("data") or {}
            if obj.get("type") != "shipment" or not _REF_RE.match(_clean(obj.get("id"))):
                return None  # carrier has not answered yet
            shipment_id = _clean(obj.get("id"))
        doc = self._request("GET", f"/shipments/{shipment_id}", params={"include": "containers"})
        attrs = ((doc or {}).get("data") or {}).get("attributes")
        if not isinstance(attrs, dict):
            return None
        lfds = []
        for inc in (doc.get("included") or [])[:200]:
            if isinstance(inc, dict) and inc.get("type") == "container":
                lfd = _to_date(((inc.get("attributes") or {}).get("pickup_lfd")))
                if lfd:
                    lfds.append(lfd)
        snap = TrackingSnapshot(
            provider=self.name, provider_ref=f"shp:{shipment_id}",
            eta_destination_port=_to_date(attrs.get("pod_eta_at")),
            actual_arrival=_to_date(attrs.get("pod_ata_at")),
            last_free_day=min(lfds) if lfds else None,
            vessel_name=_clean(attrs.get("pod_vessel_name")),
            voyage_number=_clean(attrs.get("pod_voyage_number"), 40),
            destination_port=_clean(attrs.get("port_of_discharge_name")),
        )
        if not (snap.eta_destination_port or snap.actual_arrival):
            return None
        return snap


class VizionProvider(_HttpProvider):
    name = "vizion"
    base_url = "https://prod.vizionapi.com"

    # Event descriptions/codes that mean "arrived at port of discharge".
    _ARRIVAL_TEXT = ("vessel arrival", "vessel arrived", "arrival at pod")
    _ARRIVAL_CODES = ("va", "vad")

    def _headers(self) -> dict:
        return {"X-API-Key": self._key, "Content-Type": "application/json",
                "Accept": "application/json"}

    def subscribe(self, *, container_number: str, bol_number: str, carrier_scac: str) -> str:
        body: dict = {}
        container = normalize_container(container_number)
        if container:
            body["container_id"] = container
        elif bol_number:
            body["bill_of_lading"] = _clean(bol_number, 40)
        else:
            raise TrackingProviderError("A container or B/L number is required")
        if carrier_scac:
            if not _SCAC_RE.match(carrier_scac.upper()):
                raise TrackingProviderError("Invalid carrier SCAC code")
            body["carrier_code"] = carrier_scac.upper()
        data = self._request("POST", "/references", json=body) or {}
        ref = _clean(data.get("id") or (data.get("reference") or {}).get("id"))
        if not _REF_RE.match(ref):
            raise TrackingProviderError("Vizion did not return a reference id")
        return ref

    def fetch(self, provider_ref: str) -> Optional[TrackingSnapshot]:
        if not _REF_RE.match(provider_ref or ""):
            raise TrackingProviderError("Unknown Vizion reference")
        data = self._request("GET", f"/references/{provider_ref}/updates")
        updates = data if isinstance(data, list) else (data or {}).get("updates") if isinstance(data, dict) else None
        if not isinstance(updates, list) or not updates:
            return None
        latest = updates[-1] if isinstance(updates[-1], dict) else {}
        payload = latest.get("payload") if isinstance(latest.get("payload"), dict) else latest
        eta = ata = None
        vessel = voyage = port = ""
        for ev in (payload.get("events") or [])[:500]:
            if not isinstance(ev, dict):
                continue
            text = str(ev.get("description", "")).lower()
            code = str(ev.get("event_code", "")).strip().lower()
            if code not in self._ARRIVAL_CODES and not any(k in text for k in self._ARRIVAL_TEXT):
                continue
            when = _to_date(ev.get("timestamp"))
            if not when:
                continue
            if ev.get("estimated") is True or ev.get("actual") is False:
                eta = when
            else:
                ata = when
            vessel = _clean((ev.get("vessel") or {}).get("name") if isinstance(ev.get("vessel"), dict) else ev.get("vessel")) or vessel
            voyage = _clean(ev.get("voyage"), 40) or voyage
            loc = ev.get("location") if isinstance(ev.get("location"), dict) else {}
            port = _clean(loc.get("name") or loc.get("unlocode")) or port
        if not (eta or ata):
            return None
        return TrackingSnapshot(provider=self.name, provider_ref=provider_ref,
                                eta_destination_port=eta or ata, actual_arrival=ata,
                                vessel_name=vessel, voyage_number=voyage, destination_port=port)


PROVIDERS: dict[str, type[_HttpProvider]] = {"terminal49": Terminal49Provider, "vizion": VizionProvider}


def tracking_enabled(settings: Any) -> bool:
    return bool(getattr(settings, "logistics_enabled", False)) and bool(
        getattr(settings, "vessel_tracking_enabled", False))


def get_configured_provider(settings: Any, client: Optional[httpx.Client] = None) -> Optional[_HttpProvider]:
    """The provider chosen in settings, or None when tracking is off/unconfigured."""
    if not tracking_enabled(settings):
        return None
    name = str(getattr(settings, "vessel_tracking_provider", "terminal49")).lower()
    key = getattr(settings, f"{name}_api_key", "") if name in PROVIDERS else ""
    if not key:
        return None
    return PROVIDERS[name](key, client=client)


# ─── Ledger mapping ──────────────────────────────────────────────────────────


def snapshot_to_events(company_id: str, shipment_id: str, snapshot: TrackingSnapshot,
                       previous_eta: Optional[date]) -> list[LogisticsEvent]:
    ref = f"{snapshot.provider}:{snapshot.provider_ref}"
    out: list[LogisticsEvent] = []
    if snapshot.eta_destination_port and snapshot.eta_destination_port != previous_eta:
        out.append(LogisticsEvent(
            company_id=company_id, shipment_id=shipment_id, kind="eta",
            source=SourceType.CARRIER_API, source_ref=ref,
            payload={"eta": snapshot.eta_destination_port.isoformat(), "location": "destination_port",
                     "previous_eta": previous_eta.isoformat() if previous_eta else "",
                     "provider": snapshot.provider, "vessel_name": snapshot.vessel_name,
                     "voyage_number": snapshot.voyage_number},
        ))
    if snapshot.actual_arrival:
        out.append(LogisticsEvent(
            company_id=company_id, shipment_id=shipment_id, kind="milestone", code="vessel_arrived",
            source=SourceType.CARRIER_API, source_ref=ref,
            occurred_at=snapshot.actual_arrival.isoformat(),
            payload={"provider": snapshot.provider, "port": snapshot.destination_port},
        ))
    if snapshot.last_free_day:
        out.append(LogisticsEvent(
            company_id=company_id, shipment_id=shipment_id, kind="port_terms",
            source=SourceType.TERMINAL_API, source_ref=ref,
            payload={"last_free_day": snapshot.last_free_day.isoformat()},
        ))
    return out


@dataclass
class EtaChangeAlert:
    shipment_id: str
    previous_eta: Optional[date]
    new_eta: date
    provider: str

    @property
    def delay_days(self) -> Optional[int]:
        return (self.new_eta - self.previous_eta).days if self.previous_eta else None

    @property
    def severity(self) -> str:
        d = self.delay_days
        if d is None:
            return "info"
        if d >= 7:
            return "critical"
        if d >= 3:
            return "warning"
        return "info"

    @property
    def message(self) -> str:
        if self.previous_eta is None:
            return f"Shipment {self.shipment_id}: carrier ETA is {self.new_eta.isoformat()}."
        d = self.delay_days or 0
        word = "later" if d > 0 else "earlier"
        return (f"Shipment {self.shipment_id}: arrival moved from {self.previous_eta.isoformat()} "
                f"to {self.new_eta.isoformat()} ({abs(d)} day{'s' if abs(d) != 1 else ''} {word}).")

    def to_dict(self) -> dict:
        return {"shipment_id": self.shipment_id,
                "previous_eta": self.previous_eta.isoformat() if self.previous_eta else None,
                "new_eta": self.new_eta.isoformat(), "delay_days": self.delay_days,
                "severity": self.severity, "provider": self.provider, "message": self.message}


@dataclass
class PollResult:
    company_id: str
    subscribed: int = 0
    polled: int = 0
    events_applied: int = 0
    errors: int = 0
    alerts: list[EtaChangeAlert] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"company_id": self.company_id, "subscribed": self.subscribed, "polled": self.polled,
                "events_applied": self.events_applied, "errors": self.errors,
                "alerts": [a.to_dict() for a in self.alerts]}


SUBSCRIPTIONS = "vessel_tracking_subscriptions"
Ingest = Callable[[Any, str, list[LogisticsEvent]], list[dict]]
_OPEN_STAGE_CODES = ("warehouse_received", "inventory_reconciled")


class VesselTrackingPoller:
    """Scheduled job body: subscribe new containers, poll, write ETAs, alert."""

    def __init__(self, db: Any, provider: VesselTrackingProvider, ingest: Ingest,
                 now: Optional[Callable[[], datetime]] = None):
        self._db, self._provider, self._ingest = db, provider, ingest
        self._now = now or (lambda: datetime.now(timezone.utc))

    def sync_subscriptions(self, company_id: str, shipments: list) -> int:
        """Create a subscription for each open ocean shipment with identifiers."""
        rows = self._load(company_id)
        have = {(r.get("shipment_id"), r.get("container_number"), r.get("bol_number")) for r in rows}
        created = 0
        for s in shipments:
            if getattr(s, "mode", "") != "ocean" or getattr(s, "cancelled", False):
                continue
            if any(s.has(code) for code in _OPEN_STAGE_CODES):
                continue
            carrier = (getattr(s, "commercial", {}) or {}).get("carrier_scac", "") or getattr(s, "carrier", "")
            scac = carrier.upper() if _SCAC_RE.match((carrier or "").upper()) else ""
            targets = [(normalize_container(c), "") for c in s.container_numbers if normalize_container(c)]
            if not targets and s.bol_number:
                targets = [("", _clean(s.bol_number, 40))]
            for container, bol in targets:
                key = (s.shipment_id, container, bol)
                if key in have:
                    continue
                self._db.table(SUBSCRIPTIONS).insert({
                    "company_id": company_id, "shipment_id": s.shipment_id,
                    "provider": self._provider.name, "container_number": container,
                    "bol_number": bol, "carrier_scac": scac, "status": "pending",
                }).execute()
                have.add(key)
                created += 1
        return created

    def _load(self, company_id: str) -> list[dict]:
        res = (self._db.table(SUBSCRIPTIONS).select("*").eq("company_id", company_id)
               .eq("provider", self._provider.name).execute())
        rows = getattr(res, "data", None)
        if not isinstance(rows, list):
            raise TrackingProviderError("subscription list unavailable")
        return [r for r in rows if isinstance(r, dict) and str(r.get("company_id")) == str(company_id)]

    def _update(self, company_id: str, row: dict, changes: dict) -> None:
        changes["last_polled_at"] = self._now().isoformat()
        (self._db.table(SUBSCRIPTIONS).update(changes)
         .eq("company_id", company_id).eq("subscription_id", row["subscription_id"]).execute())

    def poll_company(self, company_id: str) -> PollResult:
        result = PollResult(company_id=company_id)
        for row in self._load(company_id):
            if row.get("status") not in ("pending", "active"):
                continue
            try:
                ref = row.get("provider_ref") or ""
                if not ref:
                    ref = self._provider.subscribe(
                        container_number=row.get("container_number", ""),
                        bol_number=row.get("bol_number", ""),
                        carrier_scac=row.get("carrier_scac", ""))
                    self._update(company_id, row, {"provider_ref": ref, "status": "active", "last_error": ""})
                    result.subscribed += 1
                snap = self._provider.fetch(ref)
                result.polled += 1
                if snap is None:
                    continue
                previous = _to_date(row.get("last_eta")) if isinstance(row.get("last_eta"), str) else row.get("last_eta")
                events = snapshot_to_events(company_id, row["shipment_id"], snap, previous)
                outcomes = self._ingest(self._db, company_id, events) if events else []
                applied = [o for o in outcomes if o.get("applied")]
                result.events_applied += len(applied)
                # An event the ledger already holds (e.g. an unchanged last free
                # day, re-sent every poll) is persisted, not a failed write.
                persisted = [o for o in outcomes if o.get("applied") or o.get("duplicate")]
                if len(outcomes) != len(events) or len(persisted) != len(events):
                    # Leave last_eta unchanged so the next poll retries the write.
                    result.errors += 1
                    self._update(company_id, row, {"provider_ref": snap.provider_ref,
                                                   "last_error": "ledger_write_incomplete"})
                    continue
                changes: dict = {"provider_ref": snap.provider_ref, "last_error": ""}
                if snap.eta_destination_port and snap.eta_destination_port != previous:
                    changes["last_eta"] = snap.eta_destination_port.isoformat()
                if snap.eta_destination_port and previous and snap.eta_destination_port != previous:
                    result.alerts.append(EtaChangeAlert(row["shipment_id"], previous,
                                                        snap.eta_destination_port, snap.provider))
                if snap.actual_arrival:
                    changes["status"] = "stopped"
                self._update(company_id, row, changes)
            except TrackingProviderError as exc:
                result.errors += 1
                log.warning("vessel tracking poll failed (%s)", type(exc).__name__)
                self._update(company_id, row, {"last_error": _clean(str(exc), 200)})
        return result


class ProviderVesselAdapter:
    """Bridges a container-tracking provider into the Stage 5 ``TransitTracker``.

    ``refs`` maps a booking reference or container number to the provider
    reference id. Unknown references or provider errors return "unavailable",
    never placeholder data.
    """

    def __init__(self, provider: VesselTrackingProvider, refs: dict[str, str]):
        self._provider = provider
        self._refs = {k.strip().upper(): v for k, v in refs.items()}
        self._cache: dict[str, Optional[TrackingSnapshot]] = {}

    def _snapshot(self, key: str) -> Optional[TrackingSnapshot]:
        ref = self._refs.get((key or "").strip().upper())
        if not ref:
            return None
        if ref not in self._cache:
            try:
                self._cache[ref] = self._provider.fetch(ref)
            except TrackingProviderError:
                self._cache[ref] = None
        return self._cache[ref]

    def get_position(self, container_number: str) -> dict:
        snap = self._snapshot(container_number)
        if snap is None:
            return {"status": "unknown", "current_port": None, "updated_eta": None,
                    "vessel_name": None, "source": "unavailable"}
        return {"lat": None, "lon": None,
                "status": "arrived" if snap.actual_arrival else "in_transit",
                "current_port": snap.destination_port if snap.actual_arrival else "",
                "updated_eta": snap.eta_destination_port.isoformat() if snap.eta_destination_port else None,
                "vessel_name": snap.vessel_name, "source": snap.provider}

    def get_eta(self, booking_ref: str) -> Optional[str]:
        snap = self._snapshot(booking_ref)
        return snap.eta_destination_port.isoformat() if snap and snap.eta_destination_port else None
