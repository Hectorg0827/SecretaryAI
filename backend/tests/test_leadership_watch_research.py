"""Watch items and the background research job (fixtures only, no network)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.leadership import research as r
from app.leadership import watch as w
from leadership_fakes import FakeDB

FIX = Path(__file__).parent / "fixtures" / "research"
CO, OTHER = "co-a", "co-b"
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
RSS = "https://www.example-abc.nj.gov/rss"
ATOM = "https://www.example-ttb.gov/atom"


def fixture_fetch(url: str) -> bytes:
    return {RSS: (FIX / "nj_abc.rss.xml").read_bytes(),
            ATOM: (FIX / "ttb.atom.xml").read_bytes()}[url]


def test_feed_url_validation_blocks_unsafe_addresses():
    for bad in ["http://example.com/feed", "https://127.0.0.1/feed", "https://localhost/x",
                "https://user:pw@example.com/x", "file:///etc/passwd", "https://svc.internal/x"]:
        with pytest.raises(ValidationError):
            w.WatchCreate(topic="t", feed_urls=[bad])
    ok = w.WatchCreate(topic="NJ RTD rules", region="NJ", feed_urls=[RSS, RSS], keywords=["RTD"])
    assert ok.feed_urls == [RSS] and ok.frequency == "weekly"


def test_watch_items_tenant_scoped_and_confirmation_flow():
    db = FakeDB()
    item = w.create_watch_item(db, CO, "u1", w.WatchCreate(topic="NJ RTD"), created_via="chat")
    assert item["status"] == "proposed"
    with pytest.raises(w.WatchNotFound):
        w.get_watch_item(db, OTHER, item["id"])
    with pytest.raises(ValueError):
        w.update_watch_item(db, CO, item["id"], w.WatchUpdate(status="active"))
    confirmed = w.confirm_watch_item(db, CO, item["id"], "u1")
    assert confirmed["status"] == "active" and confirmed["confirmed_by"] == "u1"
    paused = w.update_watch_item(db, CO, item["id"], w.WatchUpdate(status="paused", frequency="daily"))
    assert paused["status"] == "paused" and paused["frequency"] == "daily"
    assert w.list_watch_items(db, OTHER) == []


def test_parse_rss_and_atom_fixtures():
    rss = r.parse_feed((FIX / "nj_abc.rss.xml").read_bytes(), feed_url=RSS)
    assert [e.title for e in rss] == ["Bulletin: RTD canned cocktail labeling", "Office closure for holidays"]
    assert rss[0].excerpt == "New guidance for RTD products & spirits-based seltzers."
    assert rss[0].published_at == "2026-12-14T10:00:00+00:00"
    atom = r.parse_feed((FIX / "ttb.atom.xml").read_bytes())
    assert atom[0].source_url == "https://www.example-ttb.gov/news/rtd"
    assert atom[0].published_at == "2026-12-10T12:00:00+00:00"


def test_dtd_and_garbage_are_refused():
    with pytest.raises(r.FeedUnsafe):
        r.parse_feed((FIX / "bomb.xml").read_bytes())
    with pytest.raises(r.FeedUnsafe):
        r.parse_feed(b"<html><body>no</body></html>")
    with pytest.raises(r.FeedUnsafe):
        r.parse_feed(b"x" * (r.MAX_FEED_BYTES + 1))


def _active(db, company=CO, **kw):
    item = w.create_watch_item(db, company, "u1", w.WatchCreate(
        topic="RTD rules", feed_urls=[RSS, ATOM], keywords=["rtd", "ready-to-drink"], **kw), confirm=True)
    return item


def test_job_stores_unverified_findings_dedupes_and_respects_frequency():
    db = FakeDB()
    item = _active(db)
    w.create_watch_item(db, CO, "u1", w.WatchCreate(topic="never confirmed", feed_urls=[RSS]),
                        created_via="chat")  # proposed: must not be checked
    adapter = r.RssAtomAdapter(fetch=fixture_fetch)
    first = r.run_research_for_company(db, CO, adapters=[adapter], now=NOW)
    assert first == {"items_checked": 1, "findings_stored": 2, "duplicates": 0, "failed_items": 0}
    rows = db.tables["research_findings"]
    assert {x["verification_status"] for x in rows} == {"unverified"}
    assert all(x["source_url"].startswith("https://") and x["watch_item_id"] == item["id"] for x in rows)
    # Not due again until a week has passed.
    again = r.run_research_for_company(db, CO, adapters=[adapter], now=NOW + timedelta(days=1))
    assert again["items_checked"] == 0
    later = r.run_research_for_company(db, CO, adapters=[adapter], now=NOW + timedelta(days=8))
    assert later["findings_stored"] == 0 and later["duplicates"] == 2


def test_one_bad_feed_does_not_stop_others():
    db = FakeDB()
    _active(db)

    def flaky(url):
        if url == RSS:
            raise OSError("down")
        return fixture_fetch(url)

    out = r.run_research_for_company(db, CO, adapters=[r.RssAtomAdapter(fetch=flaky)], now=NOW)
    assert out["findings_stored"] == 1 and out["failed_items"] == 0


def test_review_requires_reviewer_and_only_confirmed_reach_briefing():
    db = FakeDB()
    _active(db)
    r.run_research_for_company(db, CO, adapters=[r.RssAtomAdapter(fetch=fixture_fetch)], now=NOW)
    ids = [x["id"] for x in db.tables["research_findings"]]
    assert r.confirmed_findings_for_briefing(db, CO) == []
    with pytest.raises(ValueError):
        r.review_finding(db, CO, ids[0], decision="confirmed", user_id="")
    with pytest.raises(r.FindingNotFound):
        r.review_finding(db, OTHER, ids[0], decision="confirmed", user_id="u2")
    r.review_finding(db, CO, ids[0], decision="confirmed", user_id="u1", note="checked on site")
    r.review_finding(db, CO, ids[1], decision="rejected", user_id="u1")
    with pytest.raises(ValueError):
        r.review_finding(db, CO, ids[0], decision="rejected", user_id="u1")
    briefing = r.confirmed_findings_for_briefing(db, CO)
    assert [f["id"] for f in briefing] == [ids[0]]
    text = r.findings_briefing_text(briefing)
    assert "<<<DATA>>>" in text and "source: https://" in text
    r.mark_briefed(db, CO, [ids[0]])
    assert r.confirmed_findings_for_briefing(db, CO) == []


def test_https_fetch_refuses_private_hosts(monkeypatch):
    monkeypatch.setattr(r, "_public_host", lambda host: False)
    with pytest.raises(r.FeedUnsafe):
        r.https_fetch("https://feeds.example.com/rss")


def test_briefing_additions_tag_goals_and_include_only_confirmed():
    from app.leadership.briefing import leadership_briefing_additions

    db = FakeDB(owner_goals=[{"id": "g1", "company_id": CO, "title": "Cañita NJ", "status": "active",
                              "brands": ["Cañita"], "states": ["NJ"], "created_at": "2026-01-01"}])
    item = _active(db)
    db.tables["research_findings"] = [
        {"id": "f1", "company_id": CO, "watch_item_id": item["id"], "title": "Confirmed rule",
         "source_url": "https://x.example.gov/a", "verification_status": "confirmed",
         "reviewed_at": "2026-12-01", "briefed_at": None},
        {"id": "f2", "company_id": CO, "watch_item_id": item["id"], "title": "Rumour",
         "source_url": "https://x.example.gov/b", "verification_status": "unverified", "briefed_at": None},
    ]
    text, ids = leadership_briefing_additions(db, CO, "Cañita 750 low stock\nOther line")
    assert "[Related goal: Cañita NJ]" in text and "Confirmed rule" in text and "Rumour" not in text
    assert ids == ["f1"]
    db.fail_tables.update({"owner_goals", "research_findings"})
    assert leadership_briefing_additions(db, CO, "unchanged") == ("unchanged", [])


def test_research_task_is_off_by_default(monkeypatch):
    from tasks import leadership as task

    called = []
    monkeypatch.setattr(task, "get_supabase", lambda: called.append(1))
    assert task.run_research_watch_all.run() == {"status": "disabled"}
    assert called == []


def test_all_feeds_failing_is_a_failed_check_and_is_retried():
    db = FakeDB()
    item = _active(db)

    def down(url):
        raise OSError("down")

    out = r.run_research_for_company(db, CO, adapters=[r.RssAtomAdapter(fetch=down)], now=NOW)
    assert out == {"items_checked": 1, "findings_stored": 0, "duplicates": 0, "failed_items": 1}
    assert w.get_watch_item(db, CO, item["id"]).get("last_checked_at") is None
    # Next run (a day later, well inside the weekly frequency) retries and succeeds.
    again = r.run_research_for_company(db, CO, adapters=[r.RssAtomAdapter(fetch=fixture_fetch)],
                                       now=NOW + timedelta(days=1))
    assert again["items_checked"] == 1 and again["findings_stored"] == 2
