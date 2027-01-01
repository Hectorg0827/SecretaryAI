"""Pages are reused only while QuickBooks confirms that nothing changed."""
import asyncio
from datetime import date

import httpx
import pytest

from app.connectors import qbo_recent
from app.connectors.qb_online import QBOnlineAdapter


class Pages:
    def __init__(self):
        self.kept, self.markers = {}, set()

    async def get(self, key):
        return self.kept.get(key)

    async def set(self, key, value):
        self.kept[key] = value

    async def claim(self, key, _seconds):
        if key in self.markers:
            return False
        self.markers.add(key)
        return True

    async def claimed(self, key):
        return key in self.markers

    async def release(self, key):
        self.markers.discard(key)


class Books(QBOnlineAdapter):
    def __init__(self, rows):
        self.rows, self.reads, self.checks, self.changed, self.running, self.most = rows, [], [], False, 0, 0
        self._base_url, self._realm_id = "u", "r"

    async def changed_since(self, since, entities):
        self.checks.append((since, entities))
        if isinstance(self.changed, Exception):
            raise self.changed
        return self.changed, "2026-12-29T15:00:10.000-08:00"

    async def _read_pages(self, entity, where="", *, record_limit=None):
        self.reads.append((entity, where))
        self.running += 1
        self.most = max(self.most, self.running)
        await asyncio.sleep(0.001)
        self.running -= 1
        found = qbo_recent._DATES.fullmatch(where)
        return [r for r in self.rows.get(entity, [])
                if not found or found.group(1) <= r["TxnDate"] <= found.group(2)]


def question(books, pages, scope="company-1"):
    books._recent = qbo_recent.RecentReads(books, scope, pages)
    return books


ROWS = {"Invoice": [{"Id": str(n), "TxnDate": day} for n, day in enumerate(
    ("2025-12-30", "2026-01-05", "2026-01-31", "2026-02-10", "2026-12-29"))],
    "Customer": [{"Id": "9"}]}
SPAN = "TxnDate >= '2026-01-05' AND TxnDate <= '2026-02-09'"


@pytest.mark.asyncio
async def test_only_the_dates_asked_for_come_back_and_months_are_shared():
    books = question(Books(ROWS), Pages())
    assert [r["Id"] for r in await books._query_all("Invoice", SPAN)] == ["1", "2"]
    assert len(books.reads) == 2
    assert [r["Id"] for r in await books._query_all(
        "Invoice", "TxnDate >= '2026-01-01' AND TxnDate <= '2026-02-28'")] == ["1", "2", "3"]
    assert len(books.reads) == 2  # the same two months


@pytest.mark.asyncio
async def test_the_next_question_reuses_pages_only_when_nothing_changed():
    books, pages = Books(ROWS), Pages()
    await question(books, pages)._query_all("Invoice", SPAN)
    await question(books, pages)._query_all("Invoice", SPAN)
    assert len(books.reads) == 2
    assert books.checks[-1] == ("2026-12-29T15:00:05-08:00", qbo_recent.WATCHED)
    books.changed = True
    books.rows = {"Invoice": [{"Id": "7", "TxnDate": "2026-01-20"}]}
    assert [r["Id"] for r in await question(books, pages)._query_all("Invoice", SPAN)] == ["7"]
    assert len(books.reads) == 4


@pytest.mark.asyncio
async def test_an_unclear_answer_about_changes_never_uses_kept_pages():
    books, pages = Books(ROWS), Pages()
    await question(books, pages)._query_all("Customer")
    books.changed = ValueError("unclear")
    kept = dict(pages.kept)
    await question(books, pages)._query_all("Invoice", SPAN)
    await books._query_all("Customer")
    assert len(books.reads) == 4 and pages.kept == kept
    assert books.most == 1  # an unconfirmed sign-in is never used side by side


@pytest.mark.asyncio
async def test_companies_never_share_pages_and_our_own_change_clears_them():
    books, pages = Books(ROWS), Pages()
    await question(books, pages, "company-1")._query_all("Customer")
    await question(books, pages, "company-2")._query_all("Customer")
    assert len(books.reads) == 2
    books._recent.forget()
    books.changed = True
    await books._query_all("Customer")
    assert len(books.reads) == 3


@pytest.mark.asyncio
async def test_reads_run_side_by_side_within_the_limit_and_once_each():
    books = question(Books(ROWS), Pages())
    year = "TxnDate >= '2025-01-01' AND TxnDate <= '2026-12-29'"
    first, second = await asyncio.gather(books._query_all("Invoice", year), books._query_all("Invoice", year))
    assert first == second and len(books.reads) == 24
    assert 1 < books.most <= qbo_recent.AT_ONCE


@pytest.mark.asyncio
async def test_a_busy_quickbooks_is_retried_and_other_errors_are_not_hidden(monkeypatch):
    async def no_wait(_seconds):
        return None
    books = question(Books(ROWS), Pages())
    request = httpx.Request("GET", "https://x")
    answers = [httpx.HTTPStatusError("busy", request=request, response=httpx.Response(429, request=request)), []]

    async def read(*_a, **_k):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    books._read_pages = read
    monkeypatch.setattr(qbo_recent.asyncio, "sleep", no_wait)
    assert await books._query_all("Customer") == []
    answers[:] = [RuntimeError("down"), [{"Id": "1"}]]
    with pytest.raises(RuntimeError):
        await books._query_all("Item")
    assert await books._query_all("Item") == [{"Id": "1"}]  # a failure is not remembered


@pytest.mark.asyncio
async def test_limits_and_moved_records_still_fail():
    books = question(Books(ROWS), Pages())
    with pytest.raises(ValueError, match="bounded"):
        await books._query_all("Invoice", SPAN, record_limit=1)
    books = question(Books(ROWS), Pages())

    async def twice(*_a, **_k):
        return [{"Id": "1", "TxnDate": "2026-01-10"}]
    books._read_pages = twice
    with pytest.raises(ValueError, match="changed while"):
        await books._query_all("Invoice", SPAN)


@pytest.mark.asyncio
async def test_a_bounded_read_stops_downloading_at_its_limit():
    qb, asked = QBOnlineAdapter("i", "s", "a", "r", "realm"), []

    async def page(sql):
        asked.append(sql)
        return {"QueryResponse": {"Invoice": [{"Id": f"{len(asked)}-{n}"} for n in range(1000)]}}

    async def unchanged(*_a):
        return False, "2026-12-29T15:00:10.000-08:00"
    qb._query, qb.changed_since = page, unchanged
    qb._recent = qbo_recent.RecentReads(qb, "company-1", Pages())
    with pytest.raises(ValueError, match="bounded"):
        await qb._query_all("Invoice", record_limit=2000)
    assert len(asked) == 3


def test_parts_cover_every_day_once():
    parts = qbo_recent.split_dates("CreditMemo", "TxnDate >= '2025-12-30' AND TxnDate <= '2026-12-29'")
    assert parts[0] == "TxnDate >= '2025-10-01' AND TxnDate <= '2025-12-31'" and len(parts) == 5
    assert qbo_recent.split_dates("Invoice", "TxnDate >= '2028-02-03' AND TxnDate <= '2028-02-04'") == [
        "TxnDate >= '2028-02-01' AND TxnDate <= '2028-02-29'"]
    for entity, where in (("Invoice", "Balance > '0'"), ("Item", ""), ("Bill", SPAN),
                          ("Invoice", "TxnDate >= '2010-01-01' AND TxnDate <= '2026-01-01'")):
        assert qbo_recent.split_dates(entity, where) == [where]


def test_kept_pages_are_encrypted_and_expire(monkeypatch):
    saved = {}

    class Redis:
        def set(self, key, value, ex):
            saved[key] = (value, ex)

        def get(self, key):
            return saved[key][0]
    pages = qbo_recent.RedisPages()
    pages._client = Redis()
    pages._set("k", [{"Id": "1", "Name": "Bodega Sol"}])
    assert saved["k"][1] == 600 and "Bodega" not in saved["k"][0]
    assert pages._get("k") == [{"Id": "1", "Name": "Bodega Sol"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("body,expected", [
    ({"CDCResponse": [{"QueryResponse": [{}, {}]}], "time": "t"}, (False, "t")),
    ({"CDCResponse": [{"QueryResponse": [{}, {"Invoice": [{"Id": "1", "status": "Deleted"}]}]}], "time": "t"}, (True, "t")),
    ({"CDCResponse": [{"Fault": {}}], "time": "t"}, None),
    ({"CDCResponse": [], "time": "t"}, None),
    ({"CDCResponse": [{"QueryResponse": [{}]}]}, None),
])
async def test_reading_quickbooks_change_answers(monkeypatch, body, expected):
    real = httpx.AsyncClient
    monkeypatch.setattr("app.connectors.qb_online.httpx.AsyncClient", lambda **k: real(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=body)), **k))
    qb = QBOnlineAdapter("i", "s", "a", "r", "realm")
    if expected is None:
        with pytest.raises(ValueError):
            await qb.changed_since("2026-12-29T00:00:00+00:00", "Invoice")
    else:
        assert await qb.changed_since("2026-12-29T00:00:00+00:00", "Invoice") == expected


@pytest.mark.asyncio
async def test_expected_date_comes_from_a_custom_field_and_the_memo_is_kept():
    base = {"POStatus": "Open", "TotalAmt": 1, "VendorRef": {"value": "v", "name": "Brewery"}, "TxnDate": "2026-11-02"}
    books = question(Books({"PurchaseOrder": [
        {**base, "Id": "1", "CustomField": [{"Name": "Expected Date", "StringValue": "12/11/2026"}]},
        {**base, "Id": "2", "PrivateNote": "LATE: expected Dec 11"},
        {**base, "Id": "3", "CustomField": [{"Name": "Delivery", "StringValue": "soon"}]}]}), Pages())
    orders = await books.get_open_purchase_orders_read_only()
    assert [(o["expected_date"], o["memo"]) for o in orders] == [
        ("2026-12-11", None), (None, "LATE: expected Dec 11"), (None, None)]
    from app.intelligence.business_lookup import open_supplier_orders
    found = open_supplier_orders(orders, [], date(2026, 12, 29))
    assert found["open_without_expected_date"][0]["days_since_ordered"] == 57
    assert found["open_without_expected_date"][0]["memo"] == "LATE: expected Dec 11"


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", [False, True])
async def test_pages_opened_together_download_each_month_once(monkeypatch, changed):
    monkeypatch.setattr(qbo_recent, "LOOK_EVERY", 0.001)
    pages, one, two = Pages(), Books(ROWS), Books(ROWS)
    if changed:  # both notice the same change at the same moment
        await question(Books(ROWS), pages)._query_all("Invoice", SPAN)
        for books in (one, two):
            answers = [True]

            async def changed_since(_since, _entities, answers=answers):
                await asyncio.sleep(0.001)  # both ask before either starts a new set
                return (answers.pop() if answers else False), "2026-12-29T15:00:30.000-08:00"
            books.changed_since = changed_since
    first, second = await asyncio.gather(question(one, pages)._query_all("Invoice", SPAN),
                                         question(two, pages)._query_all("Invoice", SPAN))
    assert [r["Id"] for r in first] == [r["Id"] for r in second] == ["1", "2"]
    assert len(one.reads) + len(two.reads) == 2
    assert pages.markers == set()


@pytest.mark.asyncio
async def test_when_the_first_reader_fails_the_other_reads_for_itself(monkeypatch):
    monkeypatch.setattr(qbo_recent, "LOOK_EVERY", 0.001)
    pages, one, two = Pages(), Books(ROWS), Books(ROWS)

    async def fail(*_a, **_k):
        await asyncio.sleep(0.005)
        raise RuntimeError("down")
    one._read_pages = fail
    first, second = await asyncio.gather(question(one, pages)._query_all("Customer"),
                                         question(two, pages)._query_all("Customer"), return_exceptions=True)
    failed, read = (first, second) if isinstance(first, Exception) else (second, first)
    assert isinstance(failed, RuntimeError) and read == [{"Id": "9"}]
    assert pages.markers == set()


@pytest.mark.asyncio
async def test_without_redis_nobody_waits(monkeypatch):
    class Down(Pages):
        async def claim(self, *_a):
            return None
    books = question(Books(ROWS), Down())
    assert await books._query_all("Customer") == [{"Id": "9"}]
