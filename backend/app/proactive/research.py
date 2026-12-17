"""Fixed public indexes, no user-supplied URLs, browser sessions or search queries."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from time import monotonic
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urldefrag

import httpx

from app.scheduler.dashboard_snapshot import (
    read_snapshot, snapshot_freshness, validate_dashboard_cached_payload,
)
from .engine import Plan, fingerprint, normal, observe, stamp

NJ = "https://www.njoag.gov/about/divisions-and-offices/division-of-alcoholic-beverage-control-home/"
FL_RULES = "FL distributor rules"
REFERENCE_PDFS = {
    "NJ eCPL FAQ": "https://nj.gov/oag/abc/downloads/eCPL_faqs_010826.pdf",
    "NJ eCPL advisory 2025-03": "https://www.nj.gov/oag/abc/downloads/AN%202025-03-eCPL-Advisory-Notice.pdf",
}
INDEXES = {
    "NJ ABC notices": NJ + "abc-advisories-notices-orders-and-special-rulings/",
    "NJ ABC price lists": NJ + "licensing-bureau-applications-and-information/current-price-list-cpl/",
    "NY SLA guidance": "https://sla.ny.gov/guidance-documents",
    "FL ABT notices": "https://www2.myfloridalicense.com/alcoholic-beverages-and-tobacco/news-and-notices/",
    "Beverage Industry": "https://www.bevindustry.com/topics/2644-new-products",
    FL_RULES: "https://flrules.org/gateway/ChapterHome.asp?Chapter=61A-4",
    **REFERENCE_PDFS,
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


def trusted(name: str, url: str) -> bool:
    try:
        p = urlsplit(url)
        hosts = {"flrules.org", "www.flrules.org"} if name == FL_RULES else HOSTS[name[:2]]
        return (p.scheme == "https" and p.netloc in hosts and len(url) <= 700
                and not re.search(r"[\s\\\x00-\x1f]", url))
    except ValueError:
        return False


class FloridaRules(HTMLParser):
    """The rule title and effective date are cells beside the rule-number link."""
    def __init__(self):
        super().__init__()
        self.links = {}
        self.row = []
        self.href = ""

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row, self.href = [], ""
        elif tag == "a":
            raw = (dict(attrs).get("href") or "").strip().replace(" ", "%20")
            href = urljoin(INDEXES[FL_RULES], raw)
            if trusted(FL_RULES, href) and urlsplit(href).path.lower() == "/gateway/ruleno.asp":
                self.href = href

    def handle_data(self, text):
        self.row.append(text)

    def handle_endtag(self, tag):
        if tag != "tr" or not self.href:
            return
        title = " ".join(" ".join(self.row).split())
        rule = re.search(r"\b61A-4\.\d{3,5}\b", title, re.I)
        if (rule and rule[0].lower() in self.href.lower() and
                re.search(r"\b\d{1,2}/\d{1,2}/\d{4}\b", title)):
            self.links[self.href] = title[:240]
        self.href = ""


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


def read_pdf(raw: bytes) -> tuple[str, list[str]]:
    if not raw.startswith(b"%PDF-"):
        raise ValueError("Expected PDF")
    # A fixed local program, bounded input/time/memory and no inherited
    # environment secrets. Parsing failures mark coverage incomplete.
    try:
        response = subprocess.run(
            ["python3", "-I", "pdf_excerpt.py"], cwd=Path(__file__).resolve().parent,
            env={"PATH": str(Path(sys.executable).parent)}, shell=False, input=raw,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=5,
        )
        pages = json.loads(response.stdout)
    except (subprocess.SubprocessError, ValueError, OSError):
        raise ValueError("Could not read document") from None
    return hashlib.sha256(raw).hexdigest(), pages


def excerpt(pages, focus):
    # Copy an exact text span, preserving page attribution. No legal inference.
    for term in [focus, "wholesale", "price list", "effective", "notice", ""]:
        for number, text in enumerate(pages, 1):
            if not term and len(text) < 16:
                continue
            match = re.search(re.escape(term), text, re.I)
            if match:
                start = max(0, match.start() - 45)
                return f" · PDF p. {number} · “{text[start:start+210]}”"
    return ""


class PublicReader:
    """Cache only public bytes for one bounded batch. Never cache a user's matches."""
    def __init__(self, enabled: bool, client=None):
        self.enabled = enabled
        self.cache = {}
        self.remaining = 25
        self.client = client
        self.deadline = monotonic() + 135

    def read(self, name, url, pdf=False):
        if not self.enabled or not trusted(name, url):
            raise ValueError("Research unavailable")
        cache_key = (url, pdf)
        if cache_key in self.cache:
            return self.cache[cache_key]
        if self.remaining <= 0 or monotonic() > self.deadline:
            raise ValueError("Batch budget exhausted")
        self.remaining -= 1
        get = self.client.stream if self.client else httpx.stream
        options = {} if self.client else {"trust_env": False}
        with get("GET", url, timeout=5, follow_redirects=False,
                 headers={"Accept-Encoding": "identity", "User-Agent": "LionBI-NoticeMonitor/1.0"}, **options) as r:
            r.raise_for_status()
            if r.status_code != 200 or r.headers.get("content-encoding", "identity") != "identity":
                raise ValueError("Unsupported response")
            buf = bytearray()
            for chunk in r.iter_bytes(chunk_size=32768):
                buf.extend(chunk)
                if len(buf) > 2_500_000 or monotonic() > self.deadline:
                    raise ValueError("Response too large")
            if pdf:
                value = read_pdf(bytes(buf))
            else:
                if "text/html" not in r.headers.get("content-type", ""):
                    raise ValueError("Expected index")
                doc = FloridaRules() if name == FL_RULES else Links(name)
                encoding = r.encoding or "utf-8"
                if encoding.lower() not in {"utf-8", "windows-1252", "iso-8859-1", "us-ascii"}:
                    raise ValueError("Unsupported index encoding")
                doc.feed(buf.decode("utf-8-sig" if encoding.lower() == "utf-8" else encoding))
                doc.close()
                if not doc.links:
                    raise ValueError("No matching listings")
                if len(doc.links) > 800:
                    raise ValueError("Index exceeds listing limit")
                value = doc.links
        self.cache[cache_key] = value
        return value


def relevance(plan: Plan, text: str) -> tuple[bool, bool]:
    """A brand mention or a broad operating change can earn briefing space."""
    phrase, words = normal(plan.focus), normal(text)
    matched = bool(phrase) and f" {phrase} " in f" {words} "
    if phrase in {"rtd", "rtds", "ready to drink"}:
        matched = bool(re.search(r"\b(?:rtds?|ready to drink)\b", words))
    broad = re.search(r"\b(?:price lists?|price posting|ecpl|cpl|wholesalers?|wholesale|"
                      r"importers?|distributors?|labeling|packaging|taxes|recall|all licensees)\b", words)
    return matched, bool(not phrase or matched or broad)


def index_changes(data: dict, plan: Plan, name: str, reader: PublicReader, now: datetime,
                  visible: datetime, prioritize=None) -> str:
    # These references have independent coverage. A readable PDF never
    # implies that new listings could be discovered on the agency index.
    links = ({INDEXES[name]: name} if name in REFERENCE_PDFS else reader.read(name, INDEXES[name]))
    old = data["baselines"].get(name)
    current, candidates = {}, []
    pdf_slots, gaps = 3, 0
    for url, title in links.items():
        if name not in REFERENCE_PDFS and url in REFERENCE_PDFS.values():
            continue
        if plan.topic == "market" and not relevance(plan, title)[0]:
            continue
        key = fingerprint(url)
        previous = (old or {}).get(key)
        digest = fingerprint(normal(title))
        body_hash = previous[1] if previous else None
        passage = ""
        if pdf_slots and urlsplit(url).path.lower().endswith(".pdf") and not urlsplit(url).query:
            pdf_slots -= 1
            try:
                body_hash, pages = reader.read(name, url, pdf=True)
                passage = excerpt(pages, plan.focus)
            except (ValueError, httpx.HTTPError):
                if name in REFERENCE_PDFS:
                    raise
                gaps += 1
        current[key] = [digest, body_hash]
        if old is None:
            continue
        if previous and previous[0] == digest and previous[1] == body_hash:
            continue
        recovered = previous and not previous[1] and body_hash and previous[0] == digest
        change = ("Linked document now readable" if recovered else
                  "Linked document or title changed" if previous else "New listing since the last check")
        candidates.append((key, title, url, change, passage))
    # Rank only. A model response is never authority to omit or execute anything.
    preferred = prioritize([c[1] for c in candidates]) if prioritize and candidates else set()
    ranking_gap = preferred is None
    preferred = preferred or set()
    for index, (key, title, url, change, passage) in enumerate(candidates):
        market = plan.topic == "market"
        match, relevant = relevance(plan, title + " " + passage)
        if market:
            body = f"Matched {plan.focus} in industry coverage. Verify availability in {plan.state} before outreach."
            kind = "market"
        else:
            stage = ("Proposal" if "propos" in title.lower() else
                     "Guidance" if "guidance" in title.lower() else "Agency publication")
            scope = f"mentions {plan.focus}" if match else f"may affect {plan.state} operations"
            body = f"{stage} {scope}. Verify the text, dates and applicability with the filing owner."
            kind = "notice"
        evidence = change + (passage or " · Listing title only")
        if observe(data, now, key=key, kind=kind, title=title, body=body,
                   source=name, url=url, evidence=evidence + " · " + stamp(now),
                   visible=visible, material=str(current[key])):
            data["items"][0]["priority"] = int(match) + int(index in preferred)
            data["items"][0]["review_only"] = not market and not relevant
    data["baselines"][name] = current
    status = "Baseline saved" if old is None else f"{len(candidates)} changed listings"
    if gaps:
        status += f" · {gaps} linked PDF check(s) unavailable"
    if ranking_gap:
        status += " · AI ordering skipped, using local ranking"
    return status


def stock(data: dict, db, company: str, plan: Plan, now: datetime, visible: datetime) -> str:
    source = read_snapshot(db, company, "dashboard_summary")
    if not source or snapshot_freshness(source.get("generated_at"), now=now)["status"] != "fresh":
        raise ValueError("Unavailable recent inventory")
    payload = validate_dashboard_cached_payload(source["payload"])
    for item in payload["inventory_alerts"]:
        title, status = item["product_name"], item["stock_status"]
        if plan.focus and not relevance(plan, title)[0]:
            continue
        if not item.get("item_id") or not title or status not in {"low", "critical", "out_of_stock"}:
            raise ValueError("Unverified inventory")
        observe(data, now, key=fingerprint("stock/" + str(item["item_id"])), kind="stock",
                title=title[:200], body=f"Stock flagged as {status.replace('_', ' ')}. Confirm availability and open orders.",
                source="Dashboard · partial inventory", evidence=f"Snapshot {source['generated_at']}. Unreconciled.",
                material=title + status, urgent=status in {"critical", "out_of_stock"}, visible=visible)
    # Absence from partial inventory coverage does not prove a restock.
    return "Partial snapshot · " + str(source["generated_at"])
