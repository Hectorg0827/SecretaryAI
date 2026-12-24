"""Monthly review of every law, tax, tariff and fee used in prices.

For each confirmed rate Lola opens its official page and compares:

* the U.S. tariff schedule is read as data, so a new duty is recognized
  exactly and becomes a rate change by itself;
* on other official pages she checks that the confirmed number is still
  printed there and whether the page changed since last month;
* pages she cannot read (PDFs, blocked or script-only pages) are listed for
  Compliance to check by hand. "Could not check" is never shown as "no change".

She also lists new Federal Register notices about tariffs, customs fees and
alcohol tax, because a new law appears there before any rate table changes.

Only https pages on .gov sites are opened. Page text is untrusted data: it is
compared with plain code, never executed and never sent to a model.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html import unescape
from typing import Callable, Optional
from urllib.parse import quote, urljoin, urlsplit

from app.intelligence.compliance.department.rulebook import Rule, is_usable_as_fact
from app.pricing_desk import store, workflow
from app.pricing_desk.notify import tell
from app.utils.public_host import is_public_host

log = logging.getLogger(__name__)

T_REVIEWS = "regulatory_reviews"
MAX_BYTES = 3_000_000
Fetch = Callable[[str], tuple[str, bytes]]
NOTICE_SEARCHES = (
    ("Tariffs", '"Section 301" "additional duties"'),
    ("Tariffs", '"Harmonized Tariff Schedule" "wine"'),
    ("Customs fees", '"customs user fees" "merchandise processing fee"'),
    ("Alcohol tax and labels", '"Alcohol and Tobacco Tax and Trade Bureau" "excise tax"'),
)


class PageUnreadable(RuntimeError):
    """``message`` is our own wording, safe to show."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def official(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and host.endswith(".gov") and not parts.username and not parts.password and parts.port in (None, 443)


def fetch_official(url: str) -> tuple[str, bytes]:
    """GET a public .gov page: size and time limits, redirects only within .gov."""
    import httpx

    with httpx.Client(timeout=20.0, follow_redirects=False, headers={"User-Agent": "LionBI-rate-review/1.0"}) as client:
        for _ in range(4):
            if not official(url) or not is_public_host(urlsplit(url).hostname or ""):
                raise PageUnreadable("not an official public page")
            with client.stream("GET", url) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                if response.status_code != 200:
                    raise PageUnreadable(f"the site answered {response.status_code}")
                body = b""
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise PageUnreadable("the page is too large")
                return response.headers.get("content-type", "").lower(), body
    raise PageUnreadable("too many redirects")


def page_text(content_type: str, body: bytes) -> str:
    if "pdf" in content_type or body[:5] == b"%PDF-":
        raise PageUnreadable("it is a PDF")
    text = body.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", text)
    text = " ".join(unescape(re.sub(r"<[^>]+>", " ", text)).split())
    if len(text) < 200:
        raise PageUnreadable("the page has no readable text")
    return text


def value_is_printed(text: str, value: Decimal) -> bool:
    """Is this exact number on the page, in any usual way of writing it?"""
    plain = f"{value.normalize():f}"
    forms = {plain, f"{value:.2f}" if value == value.quantize(Decimal("0.01")) else plain}
    forms |= {form[1:] for form in list(forms) if form.startswith("0.")}
    if value < 1:
        cents = f"{(value * 100).normalize():f}"
        forms |= {f"{cents} cents", f"{cents}¢", f"{cents} ¢"}
    return any(re.search(rf"(?<![\d.]){re.escape(form)}(?![\d]|\.\d)", text) for form in forms)


_DUTY = re.compile(r"^\s*(?:(?P<cents>\d+(?:\.\d+)?)\s*¢\s*/\s*liter|(?P<dollars>\$\d+(?:\.\d+)?)\s*/\s*liter)\s*$", re.I)


def tariff_schedule_value(body: bytes, hts: str) -> Decimal:
    """General duty per liter for one tariff line from the USITC data feed."""
    try:
        rows = json.loads(body)
    except ValueError as exc:
        raise PageUnreadable("the tariff schedule did not return data") from exc
    match = [r for r in rows if isinstance(r, dict) and r.get("htsno") == hts] if isinstance(rows, list) else []
    if len(match) != 1:
        raise PageUnreadable("the tariff line was not found")
    general = str(match[0].get("general") or "").strip()
    if general.lower() == "free":
        return Decimal(0)
    found = _DUTY.match(general)
    if not found:
        raise PageUnreadable("the duty is written in a new way")
    return Decimal(found["cents"]) / 100 if found["cents"] else Decimal(found["dollars"][1:])


def check_rate(rule: Rule, previous: Optional[dict], fetch: Fetch) -> dict:
    out = {"rule_id": rule.id, "rule_key": rule.rule_key, "jurisdiction": rule.jurisdiction_code, "category": rule.product_category,
           "title": rule.title, "value": f"{rule.value_decimal.normalize():f}", "unit": rule.value_unit, "source_url": rule.source_url}
    try:
        kind, body = fetch(rule.source_url or "")
        hts = (rule.value_json or {}).get("hts")
        if hts and "reststop" in (rule.source_url or "") and rule.rule_key.startswith("duty.") and hts.count(".") == 2:
            found = tariff_schedule_value(body, hts)
            return {**out, "result": "same" if found == rule.value_decimal else "changed", "found_value": f"{found.normalize():f}"}
        text = page_text(kind, body)
    except PageUnreadable as exc:
        return {**out, "result": "check_by_hand", "why": exc.message}
    except Exception:
        return {**out, "result": "check_by_hand", "why": "the page could not be opened"}
    digest = hashlib.sha256(text.encode()).hexdigest()
    if not value_is_printed(text, rule.value_decimal):
        return {**out, "result": "check_by_hand", "why": "the confirmed rate is no longer printed on the page", "digest": digest, "urgent": True}
    changed = bool(previous and previous.get("digest") and previous["digest"] != digest)
    return {**out, "result": "same", "page_changed": changed, "digest": digest}


def new_notices(since: date, fetch: Fetch) -> tuple[list[dict], bool]:
    """New Federal Register documents; second value is False if any search failed."""
    found: dict[str, dict] = {}
    complete = True
    for topic, term in NOTICE_SEARCHES:
        url = ("https://www.federalregister.gov/api/v1/documents.json?per_page=20&order=newest"
               f"&conditions%5Bterm%5D={quote(term)}&conditions%5Bpublication_date%5D%5Bgte%5D={since.isoformat()}"
               "&conditions%5Btype%5D%5B%5D=RULE&conditions%5Btype%5D%5B%5D=NOTICE&conditions%5Btype%5D%5B%5D=PRORULE")
        try:
            _, body = fetch(url)
            results = json.loads(body).get("results") or []
        except Exception:
            complete = False
            continue
        for item in results:
            link = str(item.get("html_url") or "")
            if official(link) and link not in found:
                found[link] = {"topic": topic, "title": " ".join(str(item.get("title") or "").split())[:300], "url": link,
                               "date": str(item.get("publication_date") or "")[:10], "type": str(item.get("type") or "")[:40]}
    return sorted(found.values(), key=lambda n: n["date"], reverse=True)[:40], complete


def run_review(db, company_id: str, *, started_by: str = "schedule", actor: Optional[str] = None, on: Optional[date] = None,
               fetch: Fetch = fetch_official) -> dict:
    """Run (or repeat) this month's review for one company."""
    on = on or workflow.today()
    month = on.replace(day=1)
    now = datetime.now(timezone.utc)
    rules = [r for r in store.read_rules(db, company_id) if r.status == "verified" and r.value_decimal is not None]
    past = (db.table(T_REVIEWS).select("id,company_id,review_month,results,created_at").eq("company_id", company_id)
            .order("review_month", desc=True).limit(12).execute().data) or []
    earlier = [r for r in past if str(r["review_month"])[:10] < month.isoformat()]
    before = {item.get("rule_id"): item for item in (max(earlier, key=lambda r: str(r["review_month"]))["results"] if earlier else [])}
    # A replaced rule has a new id; fall back to the same rate's last page.
    by_rate = {(i.get("rule_key"), i.get("jurisdiction"), i.get("category"), i.get("title")): i for i in before.values()}
    cache: dict[str, tuple[str, bytes]] = {}

    def once(url: str) -> tuple[str, bytes]:
        if url not in cache:
            cache[url] = fetch(url)
        return cache[url]

    results, changes = [], []
    for rule in rules:
        item = check_rate(rule, before.get(rule.id) or by_rate.get((rule.rule_key, rule.jurisdiction_code, rule.product_category, rule.title)), once)
        item["recheck_due"] = not is_usable_as_fact(rule, now=now) and not (rule.effective_from and rule.effective_from > on)
        results.append(item)
        if item["result"] == "changed":
            try:
                made = workflow.create_change(
                    db, company_id, actor=None, found_by="monthly_review", rule_key=rule.rule_key, jurisdiction=rule.jurisdiction_code,
                    category=rule.product_category, title=rule.title, new_value=Decimal(item["found_value"]), unit=rule.value_unit or "",
                    value_json=rule.value_json, effective_on=on, source_url=rule.source_url or "",
                    evidence="Read from the official U.S. tariff schedule. Check the start date before confirming.")
                changes.append(str(made["change"]["id"]))
            except workflow.WorkflowError:
                pass  # already waiting for a decision
    since = date.fromisoformat(str(max((r["review_month"] for r in earlier), default=month - timedelta(days=31)))[:10])
    notices, notices_complete = new_notices(since, once)
    by_hand = [r for r in results if r["result"] == "check_by_hand"]
    summary = {"checked": len(results), "same": sum(r["result"] == "same" for r in results), "changed": len([r for r in results if r["result"] == "changed"]),
               "check_by_hand": len(by_hand), "recheck_due": sum(r["recheck_due"] for r in results), "notices": notices,
               "notices_complete": notices_complete, "rate_changes": changes}
    existing = next((r for r in past if str(r["review_month"])[:10] == month.isoformat()), None)
    values = {"results": results, "summary": summary, "started_by": started_by, "updated_at": store.now_iso()}
    if existing:
        store.write(db.table(T_REVIEWS).update(values).eq("company_id", company_id).eq("id", existing["id"]), "Review")
    else:
        store.write(db.table(T_REVIEWS).insert({**values, "company_id": company_id, "review_month": month.isoformat()}), "Review")
    urgent = any(r.get("urgent") for r in by_hand)
    parts = [f"{summary['same']} of {summary['checked']} rates are unchanged"]
    if summary["changed"]:
        parts.append(f"{summary['changed']} changed")
    if by_hand:
        parts.append(f"{len(by_hand)} need a person to look")
    if notices:
        parts.append(f"{len(notices)} new official notices to read")
    tell(db, company_id, ("compliance", "leadership"), kind="monthly_rate_review", title="Monthly law, tax and tariff review",
         body=("; ".join(parts) + ". Open Rate Changes for the details.") if rules else "No rates are confirmed yet, so there was nothing to check. Confirm your rates on the Pricing Desk.",
         key=f"rate-review:{company_id}:{month.isoformat()}:{summary['changed']}:{len(by_hand)}", urgent=urgent)
    store.audit(db, company_id, "monthly_rate_review", actor, {"month": month.isoformat(), "checked": summary["checked"]})
    return {"review_month": month.isoformat(), "results": results, "summary": summary}
