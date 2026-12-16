"""Fixed public indexes, no user-supplied URLs, browser sessions or search queries."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urldefrag

import httpx

from app.scheduler.dashboard_snapshot import (
    read_snapshot, snapshot_freshness, validate_dashboard_cached_payload,
)
from .engine import Plan, fingerprint, observe, stamp

NJ = "https://www.njoag.gov/about/divisions-and-offices/division-of-alcoholic-beverage-control-home/"
INDEXES = {
    "NJ ABC notices": NJ + "abc-advisories-notices-orders-and-special-rulings/",
    "NJ ABC price lists": NJ + "licensing-bureau-applications-and-information/current-price-list-cpl/",
    "NY SLA guidance": "https://sla.ny.gov/guidance-documents",
    "FL ABT notices": "https://www2.myfloridalicense.com/alcoholic-beverages-and-tobacco/news-and-notices/",
    "Beverage Industry": "https://www.bevindustry.com/topics/2644-new-products",
}
HOSTS = {
    "NJ": {"www.njoag.gov", "njoag.gov", "www.nj.gov", "nj.gov"},
    "NY": {"sla.ny.gov"},
    "FL": {"www2.myfloridalicense.com", "www.myfloridalicense.com"},
    "Be": {"www.bevindustry.com"},
}
NOTICE = re.compile(r"advisory|notice|proposal|order|wholesal|price list|ecpl|ruling|circular|"
                    r"amendment|rulemaking|regulation|licens|guidance|\b(?:an|ao|cpl) \d", re.I)


def sources(plan: Plan) -> list[str]:
    if plan.topic == "market":
        return ["Beverage Industry"]
    if plan.topic == "notices":
        return [s for s in INDEXES if s.startswith(plan.state)]
    return []


def normal(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.casefold())
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in s if not unicodedata.combining(c))))


def trusted(name: str, url: str) -> bool:
    try:
        p = urlsplit(url)
        return (p.scheme == "https" and p.netloc in HOSTS[name[:2]] and len(url) <= 700
                and not re.search(r"[\s\\\x00-\x1f]", url))
    except ValueError:
        return False


class Links(HTMLParser):
    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.links: dict[str, str] = {}
        self.href = ""
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = (dict(attrs).get("href") or "").strip()
            self.text = []

    def handle_data(self, data):
        if self.href:
            self.text.append(data)

    def handle_endtag(self, tag):
        if tag != "a" or not self.href:
            return
        href, self.href = self.href, ""
        if href.startswith("#"):
            return
        url = urldefrag(urljoin(INDEXES[self.name], href))[0]
        title = " ".join(" ".join(self.text).split())[:240]
        if len(title) < 8 or not trusted(self.name, url) or url == INDEXES[self.name]:
            return
        if self.name == "Beverage Industry":
            if "/articles/" not in url or title.lower().startswith("read more"):
                return
        elif not NOTICE.search(title) and not urlsplit(url).path.lower().endswith(".pdf"):
            return
        if len(title) > len(self.links.get(url, "")):
            self.links[url] = title


class PublicReader:
    """Cache only public bytes for one bounded batch. Never cache a user's matches."""
    def __init__(self, enabled: bool, client=None):
        self.enabled = enabled
        self.cache = {}
        self.remaining = 25
        self.client = client

    def read(self, name, url, pdf=False):
        if not self.enabled or not trusted(name, url):
            raise ValueError("Research unavailable")
        if url in self.cache:
            return self.cache[url]
        if self.remaining <= 0:
            raise ValueError("Batch budget exhausted")
        self.remaining -= 1
        get = self.client.stream if self.client else httpx.stream
        with get("GET", url, timeout=5, follow_redirects=False, trust_env=False,
                 headers={"Accept-Encoding": "identity", "User-Agent": "LionBI-NoticeMonitor/1.0"}) as r:
            r.raise_for_status()
            if r.status_code != 200 or r.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("Unsupported response")
            buf = bytearray()
            for chunk in r.iter_bytes(chunk_size=32768):
                buf.extend(chunk)
                if len(buf) > 2_500_000:
                    raise ValueError("Response too large")
            if pdf:
                if not buf.startswith(b"%PDF-"):
                    raise ValueError("Expected PDF")
                value = hashlib.sha256(buf).hexdigest()
            else:
                if "text/html" not in r.headers.get("content-type", ""):
                    raise ValueError("Expected index")
                doc = Links(name)
                doc.feed(buf.decode("utf-8-sig"))
                doc.close()
                if not doc.links or len(doc.links) > 800:
                    raise ValueError("No usable index")
                value = doc.links
        self.cache[url] = value
        return value


def index_changes(data: dict, plan: Plan, name: str, reader: PublicReader, now: datetime,
                  visible: datetime, prioritize=None) -> str:
    links = reader.read(name, INDEXES[name])
    old = data["baselines"].get(name)
    current, candidates = {}, []
    pdf_slots, gaps = 3, 0
    for url, title in links.items():
        if plan.topic == "market" and normal(plan.focus) not in normal(title):
            continue
        key = fingerprint(url)
        previous = (old or {}).get(key)
        digest = fingerprint(normal(title))
        body_hash = previous[1] if previous else None
        if pdf_slots and urlsplit(url).path.lower().endswith(".pdf") and not urlsplit(url).query:
            pdf_slots -= 1
            try:
                body_hash = reader.read(name, url, pdf=True)
            except (ValueError, httpx.HTTPError):
                gaps += 1
        current[key] = [digest, body_hash]
        if old is None:
            continue
        if previous and previous[0] == digest and (not previous[1] or previous[1] == body_hash):
            continue
        candidates.append((key, title, url, bool(previous)))
    # Rank only. A model response is never authority to omit or execute anything.
    preferred = prioritize([c[1] for c in candidates]) if prioritize and candidates else set()
    for index, (key, title, url, updated) in enumerate(candidates):
        market = plan.topic == "market"
        match = bool(normal(plan.focus)) and normal(plan.focus) in normal(title)
        if market:
            body = f"Matched {plan.focus} in industry coverage. Verify availability in {plan.state} before outreach."
            kind = "market"
        else:
            stage = "Proposal" if "propos" in title.lower() else "Agency publication"
            scope = f"mentions {plan.focus}" if match else f"may affect {plan.state} operations"
            body = f"{stage} {scope}. Verify the text, dates and applicability with the filing owner."
            kind = "notice"
        evidence = ("Linked document or title changed" if updated else "New listing since the last check")
        if observe(data, now, key=key, kind=kind, title=title, body=body,
                   source=name, url=url, evidence=evidence + " · " + stamp(now),
                   visible=visible, material=str(current[key])):
            data["items"][0]["priority"] = int(match) + int(index in preferred)
    data["baselines"][name] = current
    status = "Baseline saved" if old is None else f"{len(candidates)} changed listings"
    if gaps:
        status += f" · {gaps} linked PDF check(s) unavailable"
    return status


def stock(data: dict, db, company: str, plan: Plan, now: datetime, visible: datetime) -> str:
    source = read_snapshot(db, company, "dashboard_summary")
    if not source or snapshot_freshness(source.get("generated_at"), now=now)["status"] != "fresh":
        raise ValueError("Unavailable recent inventory")
    payload = validate_dashboard_cached_payload(source["payload"])
    for item in payload["inventory_alerts"]:
        title, status = item["product_name"], item["stock_status"]
        if plan.focus and normal(plan.focus) not in normal(title):
            continue
        if not item.get("item_id") or not title or status not in {"low", "critical", "out_of_stock"}:
            raise ValueError("Unverified inventory")
        observe(data, now, key=fingerprint("stock/" + str(item["item_id"])), kind="stock",
                title=title[:200], body=f"Stock flagged as {status.replace('_', ' ')}. Confirm availability and open orders.",
                source="Dashboard · partial inventory", evidence=f"Snapshot {source['generated_at']}. Unreconciled.",
                material=title + status, urgent=status in {"critical", "out_of_stock"}, visible=visible)
    # Absence from partial inventory coverage does not prove a restock.
    return "Partial snapshot · " + str(source["generated_at"])
