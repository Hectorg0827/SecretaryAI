"""Reuse QuickBooks Online pages read a moment ago, but only while nothing changed there.

Lola used to download up to two years of invoices, one page after another, for
every question. With this on, a read is split into calendar months read side
by side, and each page is kept encrypted in Redis for ten minutes at most.

Before a question uses any kept page, QuickBooks is asked for every record
changed since the pages were read (its change data capture call). Any change,
or no clear answer, means everything is read again. If Redis is down, reads
simply go to QuickBooks as before.

Pages of Lion BI opened together ask for the same months. The first one reads
a month and the others wait for it, instead of each downloading it.
"""
from __future__ import annotations

import asyncio
import base64
import calendar
import hashlib
import json
import logging
import re
import secrets
import zlib
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from app.config import get_settings
from app.utils.encryption import decrypt, encrypt

log = logging.getLogger(__name__)

KEEP_SECONDS = 600
AT_ONCE = 6                     # QuickBooks allows ten requests at a time per company
MAX_ENTRY = 6_000_000           # characters in Redis
OVERLAP = timedelta(seconds=5)
READING_SECONDS = 45            # a reader that stopped halfway is not waited for longer than this
STARTING_SECONDS = 8
LOOK_EVERY = 0.25
# A change to any of these can change a balance, a stock count or a total elsewhere.
WATCHED = ("Account,Bill,BillPayment,CreditMemo,Customer,Deposit,Invoice,Item,JournalEntry,Payment,"
           "Purchase,PurchaseOrder,RefundReceipt,SalesReceipt,Transfer,Vendor,VendorCredit")
MONTHS_PER_PART = {"Invoice": 1, "Payment": 1, "SalesReceipt": 3, "CreditMemo": 3, "RefundReceipt": 3}
_DATES = re.compile(r"TxnDate >= '(\d{4}-\d\d-\d\d)' AND TxnDate <= '(\d{4}-\d\d-\d\d)'")


class RedisPages:
    """Encrypted pages. Every failure reads as 'nothing kept'."""

    def __init__(self):
        self._client: Any = None

    def _redis(self):
        if self._client is None:
            import redis
            self._client = redis.from_url(get_settings().redis_url, decode_responses=True,
                                          socket_connect_timeout=1, socket_timeout=2)
        return self._client

    def _get(self, key: str) -> Any:
        raw = self._redis().get(key)
        if not raw:
            return None
        return json.loads(zlib.decompress(base64.b64decode(decrypt(raw, get_settings().secret_key))))

    def _set(self, key: str, value: Any) -> None:
        packed = base64.b64encode(zlib.compress(json.dumps(value, separators=(",", ":")).encode(), 3)).decode()
        if len(packed) <= MAX_ENTRY:
            self._redis().set(key, encrypt(packed, get_settings().secret_key), ex=KEEP_SECONDS)

    async def get(self, key: str) -> Any:
        try:
            return await asyncio.to_thread(self._get, key)
        except Exception as exc:
            log.warning("Recent QuickBooks pages unavailable: %s", type(exc).__name__)
            return None

    async def claim(self, key: str, seconds: int) -> Optional[bool]:
        """True: this reader goes first. False: another one is already reading. None: cannot tell."""
        try:
            return bool(await asyncio.to_thread(lambda: self._redis().set(key, "1", nx=True, ex=seconds)))
        except Exception:
            return None

    async def claimed(self, key: str) -> bool:
        try:
            return bool(await asyncio.to_thread(lambda: self._redis().exists(key)))
        except Exception:
            return False

    async def release(self, key: str) -> None:
        try:
            await asyncio.to_thread(lambda: self._redis().delete(key))
        except Exception:
            log.warning("Recent QuickBooks read marker not cleared")

    async def set(self, key: str, value: Any) -> None:
        try:
            await asyncio.to_thread(self._set, key, value)
        except Exception as exc:
            log.warning("Recent QuickBooks pages not kept: %s", type(exc).__name__)


def split_dates(entity: str, where: str) -> list[str]:
    """Whole calendar months covering ``where``, so overlapping periods share pages."""
    months, found = MONTHS_PER_PART.get(entity), _DATES.fullmatch(where)
    if not months or not found:
        return [where]
    start, end = (date.fromisoformat(v) for v in found.groups())
    if end < start or (end.year - start.year) * 12 + end.month - start.month > 40:
        return [where]
    parts, year, month = [], start.year, (start.month - 1) // months * months + 1
    while date(year, month, 1) <= end:
        last = month + months - 1
        parts.append(f"TxnDate >= '{date(year, month, 1)}' AND "
                     f"TxnDate <= '{date(year, last, calendar.monthrange(year, last)[1])}'")
        year, month = (year + 1, 1) if last == 12 else (year, last + 1)
    return parts


class RecentReads:
    """One per question. ``qb`` is the QBOnlineAdapter that does the reading."""

    def __init__(self, qb: Any, scope: str, pages: Any = None):
        self._qb, self._pages = qb, pages or RedisPages()
        self._base = "lionbi:qbo-recent:v1:" + hashlib.sha256(scope.encode()).hexdigest()
        self._start: Optional[asyncio.Task] = None
        self._reads: dict[tuple[str, str, Optional[int]], asyncio.Task] = {}
        self._limit = asyncio.Semaphore(AT_ONCE)
        self._one_at_a_time = asyncio.Semaphore(1)

    def forget(self) -> None:
        """Lion BI itself just wrote to QuickBooks: trust nothing read before."""
        self._start = None
        self._reads.clear()

    async def _find_generation(self) -> Optional[str]:
        """The id of the set of pages known to be current, or None when that cannot be known."""
        mine = None
        try:
            kept = await self._pages.get(self._base)
            known = isinstance(kept, dict) and kept.get("id") and kept.get("since")
            if known:
                changed, now = await self._qb.changed_since(kept["since"], WATCHED)
                if not changed:
                    return str(kept["id"])
            # Two pages opened together must end up with the same set, or they share nothing.
            marker = f"{self._base}:starting"
            mine = await self._pages.claim(marker, STARTING_SECONDS)
            if mine is False:
                for _ in range(int(STARTING_SECONDS / LOOK_EVERY)):
                    fresh = await self._pages.get(self._base)
                    if isinstance(fresh, dict) and fresh.get("id") and fresh["id"] != (kept or {}).get("id"):
                        return str(fresh["id"])
                    if not await self._pages.claimed(marker):
                        break
                    await asyncio.sleep(LOOK_EVERY)
            fresh = await self._pages.get(self._base) if known else None
            if isinstance(fresh, dict) and fresh.get("since") and fresh.get("id") not in (None, kept["id"]):
                # Another page noticed the change first and has already started a new set.
                changed, now = await self._qb.changed_since(fresh["since"], WATCHED)
                if not changed:
                    return str(fresh["id"])
            if not known:
                _, now = await self._qb.changed_since(
                    (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds"), "Customer")
            generation = secrets.token_hex(8)
            # QuickBooks' own clock, taken before anything is read for this set.
            since = (datetime.fromisoformat(now) - OVERLAP).isoformat(timespec="seconds")
            await self._pages.set(self._base, {"id": generation, "since": since})
            return generation
        except Exception as exc:
            log.warning("QuickBooks changes could not be checked; reading everything (%s)", type(exc).__name__)
            return None
        finally:
            if mine:
                await self._pages.release(f"{self._base}:starting")

    async def _from_other_reader(self, key: str) -> Optional[list[dict]]:
        """The page another reader is fetching right now, or None when it did not arrive."""
        for _ in range(int(READING_SECONDS / LOOK_EVERY)):
            await asyncio.sleep(LOOK_EVERY)
            # Asked before looking, so a page saved in between is not missed.
            still = await self._pages.claimed(f"{key}:reading")
            kept = await self._pages.get(key)
            if isinstance(kept, list):
                return kept
            if not still:
                return None
        return None

    async def _part(self, entity: str, where: str, limit: Optional[int]) -> list[dict]:
        if self._start is None:
            self._start = asyncio.ensure_future(self._find_generation())
        generation = await self._start
        key, mine = None, None
        if generation:
            key = f"{self._base}:{generation}:{hashlib.sha256(f'{entity}|{where}'.encode()).hexdigest()}"
            kept = await self._pages.get(key)
            if isinstance(kept, list):
                return kept
            mine = await self._pages.claim(f"{key}:reading", READING_SECONDS)
            if mine is False:
                kept = await self._from_other_reader(key)
                if kept is not None:
                    return kept
        try:
            return await self._fetch(entity, where, limit, key, bool(generation))
        finally:
            if mine:
                await self._pages.release(f"{key}:reading")

    async def _fetch(self, entity: str, where: str, limit: Optional[int], key: Optional[str], generation: bool) -> list[dict]:
        # Without a confirmed sign-in, read one at a time so only one request renews it.
        async with (self._limit if generation else self._one_at_a_time):
            for wait in (1, 3, None):
                try:
                    rows = await self._qb._read_pages(entity, where, record_limit=limit)
                    break
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code != 429 or wait is None:
                        raise
                    await asyncio.sleep(wait)
        if key:
            await self._pages.set(key, rows)
        return rows

    async def read(self, entity: str, where: str, record_limit: Optional[int]) -> list[dict]:
        tasks, parts = [], split_dates(entity, where)
        # A calendar part can hold records outside the dates asked for, so there the limit is applied below.
        limit = record_limit if parts == [where] else None
        for part in parts:
            task = self._reads.get((entity, part, limit))
            if task is None or (task.done() and (task.cancelled() or task.exception())):
                task = self._reads[(entity, part, limit)] = asyncio.ensure_future(self._part(entity, part, limit))
            tasks.append(task)
        # Shielded: another reader in this question may be waiting for the same page.
        pages = await asyncio.gather(*(asyncio.shield(t) for t in tasks))
        rows = [row for page in pages for row in page]
        if len({row["Id"] for row in rows}) != len(rows):
            raise ValueError(f"QBO {entity} changed while it was being read")
        asked = _DATES.fullmatch(where)
        if asked:
            start, end = asked.groups()
            rows = [row for row in rows if start <= str(row.get("TxnDate") or start)[:10] <= end]
        if record_limit is not None and len(rows) > record_limit:
            raise ValueError("QBO paginated read exceeds bounded document coverage")
        return rows
