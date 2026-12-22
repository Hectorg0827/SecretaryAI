"""Team Link domain tests: routing, golden rule, privacy, auto-answer, sweep, triggers."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.team_link import service as svc
from app.team_link.policy import AutoRule, CompanyPolicy, Preferences, decide_auto_answer
from app.team_link.prepare import PreparedAnswer, prepare_answer
from app.team_link.topics import detect_topic
from app.team_link import triggers
from app.team_link.partners import PartnerSharingNotSupported, require_internal, resolve_partner_recipient
from team_link_fakes import (
    AR, COMPANY_A, LOGISTICS, MANAGER, OTHER_CO_OWNER, OWNER, REP, REP2, actor, seeded_db,
)

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def db():
    return seeded_db()


@pytest.fixture
def fake_prepare(monkeypatch):
    calls = []

    async def _prep(*, responder, topic, question, adapter, db):
        calls.append({"responder": responder["id"], "role": responder["role"], "topic": topic})
        return PreparedAnswer(f"Verified {topic} for {responder['role']}", [{"tool": "x", "status": "ok"}])

    monkeypatch.setattr(svc, "prepare_answer", _prep)
    return calls


# ─── Topics ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("question,topic", [
    ("When does the Rioja container arrive?", "logistics"),
    ("Is Acme past due?", "receivables"),
    ("Has Acme paid their invoice? any payment status", "receivables"),
    ("What margin do we make on the Malbec?", "margins"),
    ("What's the landed cost of the Prosecco?", "landed_cost"),
    ("Is the Mezcal brand registered in Texas?", "compliance"),
    ("What's Rita's commission this month?", "pay"),
    ("Hello there", "general"),
])
def test_detect_topic(question, topic):
    assert detect_topic(question) == topic


# ─── Policy ──────────────────────────────────────────────────────────────────

def _auto(topic="inventory", requester=REP, company=None, prefs=None, rules=()):
    return decide_auto_answer(topic=topic, requester_user_id=requester, company=company or CompanyPolicy(),
                              prefs=prefs or Preferences(), rules=list(rules))


def test_default_is_always_ask():
    assert _auto().auto is False and _auto().reason == "no_rule"


def test_auto_rule_scopes_and_precedence():
    assert _auto(rules=[AutoRule(REP, "inventory")]).reason == "rule_person_topic"
    assert _auto(rules=[AutoRule(REP, None)]).reason == "rule_person"
    assert _auto(rules=[AutoRule(None, "inventory")]).reason == "rule_topic"
    assert _auto(requester=REP2, rules=[AutoRule(REP, None)]).auto is False
    assert _auto(rules=[AutoRule(REP, None, enabled=False)]).auto is False
    # "Always ask" overrides every rule; global off overrides too.
    assert _auto(prefs=Preferences(always_ask_topics=("inventory",)), rules=[AutoRule(REP, "inventory")]).auto is False
    assert _auto(prefs=Preferences(auto_answer_enabled=False), rules=[AutoRule(REP, None)]).auto is False


def test_company_limits_beat_personal_rules():
    assert _auto(topic="margins", rules=[AutoRule(REP, "margins")]).reason == "company_never_auto"
    # Pay stays never-auto even if an owner empties the company list.
    assert _auto(topic="pay", company=CompanyPolicy(never_auto_topics=()), rules=[AutoRule(REP, None)]).auto is False


def test_busy_until():
    prefs = Preferences(busy_mode=True, busy_until=NOW + timedelta(hours=1))
    assert prefs.is_busy(NOW) and not prefs.is_busy(NOW + timedelta(hours=2))


# ─── Suggest / routing ───────────────────────────────────────────────────────

def test_rep_asking_about_arrival_is_offered_logistics_first(db):
    out = svc.suggest(db, actor(db, REP), "When does container MSCU123 arrive?")
    assert out["topic"] == "logistics" and not out["can_answer_yourself"]
    assert out["candidates"][0]["prompt"] == "Ask Maria Lopez (logistics)?"
    ids = [c["user_id"] for c in out["candidates"]]
    assert REP2 not in ids and OTHER_CO_OWNER not in ids and REP not in ids


def test_private_topic_holder_is_never_offered(db):
    db.tables["team_link_preferences"] = [{"company_id": COMPANY_A, "user_id": LOGISTICS, "private_topics": ["logistics"]}]
    ids = [c["user_id"] for c in svc.suggest(db, actor(db, REP), "when does it arrive")["candidates"]]
    assert LOGISTICS not in ids and ids  # manager/owner still offered


def test_blocked_topic_offers_nobody(db):
    out = svc.suggest(db, actor(db, REP), "what is Rita's commission")
    assert out["blocked"] and out["candidates"] == []


def test_record_owner_ranks_first(db):
    db.tables["accounts"] = [{"id": "acct-1", "company_id": COMPANY_A, "assigned_rep_id": MANAGER}]
    out = svc.suggest(db, actor(db, REP), "is it past due", record_ref={"type": "account", "id": "acct-1"})
    assert out["candidates"][0]["user_id"] == MANAGER


def test_holder_can_answer_themselves(db):
    assert svc.suggest(db, actor(db, LOGISTICS), "when does it arrive")["can_answer_yourself"] is True


# ─── Golden rule ─────────────────────────────────────────────────────────────

def test_request_is_not_delivered_until_responder_accepts(db, fake_prepare):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS,
                                 question="When does the Rioja arrive?", adapter=object(), now=NOW))
    assert req["status"] == "pending" and req.get("final_answer") is None
    assert fake_prepare == []  # no auto answer without opt-in
    out = svc.list_outgoing(db, actor(db, REP))[0]
    assert out["status"] == "pending" and out["answer"] is None
    prepared = run(svc.prepare(db, actor(db, LOGISTICS), req["id"], adapter=object()))
    assert prepared["draft_answer"].startswith("Verified logistics for back_office")
    # Still not visible to the requester before Accept.
    assert svc.list_outgoing(db, actor(db, REP))[0]["answer"] is None
    done = svc.decide(db, actor(db, LOGISTICS), req["id"], action="accept", now=NOW)
    assert done["status"] == "delivered" and done["decided_by"] == LOGISTICS
    assert svc.list_outgoing(db, actor(db, REP))[0]["answer"] == prepared["draft_answer"]
    events = [e["event"] for e in db.tables["team_link_events"]]
    assert events == ["created", "prepared", "accepted", "delivered"]
    assert all("question" not in e and "final_answer" not in e for e in db.tables["team_link_events"])
    assert {a["event_type"] for a in db.tables["audit_events"]} >= {"team_link_created", "team_link_accepted"}


def test_preparation_runs_as_responder_not_requester(db, fake_prepare):
    req = run(svc.create_request(db, actor(db, REP), responder_id=AR, question="Is Acme past due?", now=NOW))
    run(svc.prepare(db, actor(db, AR), req["id"], adapter=object()))
    assert fake_prepare == [{"responder": AR, "role": "ar_specialist", "topic": "receivables"}]


def test_edit_sends_exact_edited_text(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA on PO 7?", now=NOW))
    svc.decide(db, actor(db, LOGISTICS), req["id"], action="edit", answer="Tuesday, berth 4.", now=NOW)
    assert svc.list_outgoing(db, actor(db, REP))[0]["answer"] == "Tuesday, berth 4."
    ev = [e for e in db.tables["team_link_events"] if e["event"] == "edited"][0]
    assert ev["shared_answer_chars"] == len("Tuesday, berth 4.") and len(ev["shared_answer_sha256"]) == 64


def test_decline_returns_polite_not_available_without_details(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", now=NOW))
    svc.decide(db, actor(db, LOGISTICS), req["id"], action="decline", now=NOW)
    view = svc.list_outgoing(db, actor(db, REP))[0]
    assert view["status"] == "not_available" and view["answer"] == svc.NOT_AVAILABLE
    assert svc.unseen_feed(db, actor(db, REP))[0]["answer"] == svc.NOT_AVAILABLE


def test_accept_without_draft_is_refused(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", now=NOW))
    with pytest.raises(svc.TeamLinkError) as exc:
        svc.decide(db, actor(db, LOGISTICS), req["id"], action="accept", now=NOW)
    assert exc.value.status == 409


def test_only_responder_can_decide_and_only_once(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", now=NOW))
    for who in (REP, REP2, MANAGER):
        with pytest.raises(svc.TeamLinkError) as exc:
            svc.decide(db, actor(db, who), req["id"], action="edit", answer="x", now=NOW)
        assert exc.value.status == 404
    svc.decide(db, actor(db, LOGISTICS), req["id"], action="edit", answer="Tue", now=NOW)
    with pytest.raises(svc.TeamLinkError) as exc:
        svc.decide(db, actor(db, LOGISTICS), req["id"], action="decline", now=NOW)
    assert exc.value.status == 409


def test_cannot_route_to_someone_who_cannot_see_the_data(db):
    with pytest.raises(svc.TeamLinkError) as exc:
        run(svc.create_request(db, actor(db, REP), responder_id=REP2, question="when does it arrive", now=NOW))
    assert exc.value.status == 404
    with pytest.raises(svc.TeamLinkError):
        run(svc.create_request(db, actor(db, REP), responder_id=OTHER_CO_OWNER, question="ETA?", now=NOW))
    with pytest.raises(svc.TeamLinkError) as exc:
        run(svc.create_request(db, actor(db, REP), responder_id=OWNER, question="Rita's commission?", now=NOW))
    assert exc.value.status == 403


def test_cross_tenant_request_id_is_not_found(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", now=NOW))
    with pytest.raises(svc.TeamLinkError) as exc:
        svc.decide(db, actor(db, OTHER_CO_OWNER), req["id"], action="decline", now=NOW)
    assert exc.value.status == 404


def test_requester_can_cancel(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", now=NOW))
    assert svc.cancel(db, actor(db, REP), req["id"])["status"] == "cancelled"


# ─── Busy, expiry, reminder, escalation ──────────────────────────────────────

def test_busy_mode_holds_requests_and_releases(db):
    svc.update_preferences(db, actor(db, LOGISTICS), {"busy_mode": True})
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", now=svc.utcnow()))
    assert req["status"] == "waiting_busy"
    assert svc.list_outgoing(db, actor(db, REP))[0]["status"] == "pending"  # busy is private
    inbox = svc.list_incoming(db, actor(db, LOGISTICS))
    assert len(inbox["waiting_busy"]) == 1 and inbox["pending"] == []
    svc.update_preferences(db, actor(db, LOGISTICS), {"busy_mode": False})
    assert len(svc.list_incoming(db, actor(db, LOGISTICS))["pending"]) == 1


def test_sweep_reminds_once_then_expires(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", now=NOW))
    db.tables["team_link_requests"][0]["created_at"] = NOW.isoformat()
    assert svc.sweep(db, NOW + timedelta(hours=1))["reminded"] == 0
    assert svc.sweep(db, NOW + timedelta(hours=25))["reminded"] == 1
    assert svc.sweep(db, NOW + timedelta(hours=26))["reminded"] == 0  # only one reminder
    assert svc.sweep(db, NOW + timedelta(hours=49))["expired"] == 1
    assert svc.list_outgoing(db, actor(db, REP))[0]["answer"] == svc.NOT_AVAILABLE
    with pytest.raises(svc.TeamLinkError):
        svc.decide(db, actor(db, LOGISTICS), req["id"], action="edit", answer="late", now=NOW)


def test_urgent_escalation_is_opt_in_and_content_free(db):
    run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="Truck waiting, ETA?",
                           urgency="urgent", now=NOW))
    db.tables["team_link_requests"][0]["created_at"] = NOW.isoformat()
    assert svc.sweep(db, NOW + timedelta(hours=5))["escalated"] == 0  # off by default
    svc.update_company_policy(db, actor(db, OWNER), {"escalation_enabled": True, "escalation_user_id": MANAGER})
    assert svc.sweep(db, NOW + timedelta(hours=5))["escalated"] == 1
    esc = svc.list_incoming(db, actor(db, MANAGER))["escalations"]
    assert len(esc) == 1 and "question" not in esc[0] and esc[0]["responder"] == "Maria Lopez"


def test_escalation_target_must_be_owner_or_manager(db):
    with pytest.raises(svc.TeamLinkError):
        svc.update_company_policy(db, actor(db, OWNER), {"escalation_user_id": REP2})
    with pytest.raises(svc.TeamLinkError) as exc:
        svc.update_company_policy(db, actor(db, MANAGER), {"escalation_enabled": True})
    assert exc.value.status == 403


# ─── Auto-answer ─────────────────────────────────────────────────────────────

def test_opt_in_auto_answer_delivers_and_logs(db, fake_prepare):
    svc.add_rule(db, actor(db, LOGISTICS), requester_id=REP, topic=None)
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", adapter=object(), now=NOW))
    assert req["status"] == "delivered" and req["decision"] == "auto_answered"
    assert fake_prepare[0]["responder"] == LOGISTICS
    assert "auto_answered" in [e["event"] for e in db.tables["team_link_events"]]
    recap = svc.auto_recap(db, actor(db, LOGISTICS), now=NOW + timedelta(hours=1))
    assert len(recap) == 1
    assert svc.auto_recap(db, actor(db, LOGISTICS), now=NOW + timedelta(hours=30)) == []


def test_one_tap_off_per_person_topic_and_all(db, fake_prepare):
    me = actor(db, LOGISTICS)
    svc.add_rule(db, me, requester_id=REP, topic=None)
    svc.turn_off_auto(db, me, scope="person", value=REP)
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", adapter=object(), now=NOW))
    assert req["status"] == "pending"
    svc.add_rule(db, me, requester_id=None, topic="logistics")
    svc.turn_off_auto(db, me, scope="all")
    req = run(svc.create_request(db, actor(db, REP2), responder_id=LOGISTICS, question="ETA?", adapter=object(), now=NOW))
    assert req["status"] == "pending" and fake_prepare == []


def test_nobody_can_create_margin_auto_rules(db):
    with pytest.raises(svc.TeamLinkError) as exc:
        svc.add_rule(db, actor(db, OWNER), requester_id=None, topic="margins")
    assert exc.value.status == 403
    with pytest.raises(svc.TeamLinkError):
        svc.add_rule(db, actor(db, REP), requester_id=None, topic="receivables")  # not a holder


def test_auto_without_verified_draft_falls_back_to_review(db, monkeypatch):
    async def _empty(**_kw):
        return PreparedAnswer(None, [])
    monkeypatch.setattr(svc, "prepare_answer", _empty)
    svc.add_rule(db, actor(db, LOGISTICS), requester_id=REP, topic=None)
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", adapter=object(), now=NOW))
    assert req["status"] == "pending"


def test_owner_can_unblock_margins_but_never_pay(db):
    svc.update_company_policy(db, actor(db, OWNER), {"never_auto_topics": [], "blocked_topics": []})
    pol = svc.load_company_policy(db, COMPANY_A)
    assert "margins" not in pol.never_auto_topics and {"pay", "personal"} <= set(pol.never_auto_topics)
    assert pol.topic_blocked("pay")


# ─── Share flow & suggestions ────────────────────────────────────────────────

def test_share_delivers_exact_preview_and_marks_suggestion(db):
    hits = triggers.past_due_before_order(
        holder_user_id=AR, past_due_accounts=[{"account_id": "a1", "account_name": "Acme"}],
        rep_order_activity=[{"account_id": "a1", "rep_user_id": REP}],
        people={REP: {"full_name": "Carlos Rep"}})
    assert svc.record_suggestions(db, COMPANY_A, hits) == 1
    assert svc.record_suggestions(db, COMPANY_A, hits) == 0  # deduped
    sug = svc.list_suggestions(db, actor(db, AR))[0]
    assert "Acme is past due" in sug["prompt"]
    svc.create_share(db, actor(db, AR), recipient_id=REP, topic="receivables",
                     answer="Acme is 45 days past due; hold new orders.", suggestion_id=sug["id"])
    assert svc.list_outgoing(db, actor(db, REP))[0]["answer"] == "Acme is 45 days past due; hold new orders."
    assert svc.list_suggestions(db, actor(db, AR)) == []


def test_not_now_dismisses(db):
    hits = triggers.overlapping_work(activity=[
        {"user_id": REP, "entity_key": "acct:acme", "entity_label": "Acme"},
        {"user_id": REP2, "entity_key": "acct:acme", "entity_label": "Acme"},
    ], people={REP: {"full_name": "Carlos"}, REP2: {"full_name": "Rita"}})
    assert svc.record_suggestions(db, COMPANY_A, hits) == 2
    sug = svc.list_suggestions(db, actor(db, REP))[0]
    assert "Rita is also working on Acme" in sug["prompt"]
    svc.dismiss_suggestion(db, actor(db, REP), sug["id"])
    assert svc.list_suggestions(db, actor(db, REP)) == []


def test_suggestions_respect_private_topics_and_roles(db):
    db.tables["team_link_preferences"] = [{"company_id": COMPANY_A, "user_id": AR, "private_topics": ["receivables"]}]
    hit = triggers.TriggerHit(AR, REP, "t", "receivables", "p", "k1")
    assert svc.record_suggestions(db, COMPANY_A, [hit]) == 0
    assert svc.record_suggestions(db, COMPANY_A, [triggers.TriggerHit(REP, REP2, "t", "receivables", "p", "k2")]) == 0
    assert svc.record_suggestions(db, COMPANY_A, [triggers.TriggerHit(AR, OTHER_CO_OWNER, "t", "receivables", "p", "k3")]) == 0


def test_share_requires_holder_role_and_unblocked_topic(db):
    with pytest.raises(svc.TeamLinkError):
        svc.create_share(db, actor(db, REP), recipient_id=REP2, topic="receivables", answer="x")
    with pytest.raises(svc.TeamLinkError):
        svc.create_share(db, actor(db, OWNER), recipient_id=REP, topic="pay", answer="x")
    with pytest.raises(svc.TeamLinkError):
        svc.create_share(db, actor(db, OWNER), recipient_id=OTHER_CO_OWNER, topic="inventory", answer="x")


# ─── Owner view ──────────────────────────────────────────────────────────────

def test_owner_view_lists_sharing_without_content(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="Secret ETA question", now=NOW))
    svc.decide(db, actor(db, LOGISTICS), req["id"], action="edit", answer="Secret answer text", now=NOW)
    rows = svc.owner_shared_view(db, actor(db, OWNER))
    assert rows[0]["shared_by"] == "Maria Lopez" and rows[0]["shared_with"] == "Carlos Rep"
    assert "Secret" not in repr(rows)
    with pytest.raises(svc.TeamLinkError):
        svc.owner_shared_view(db, actor(db, MANAGER))


# ─── Triggers ────────────────────────────────────────────────────────────────

def test_unregistered_brand_trigger():
    hits = triggers.unregistered_brand_where_rep_sells(
        holder_user_id=MANAGER,
        registrations=[{"brand": "Sol", "state_code": "TX", "status": "active"}],
        rep_sales=[{"brand": "Sol", "state_code": "TX", "rep_user_id": REP},
                   {"brand": "Sol", "state_code": "FL", "rep_user_id": REP}],
        people={REP: {"full_name": "Carlos"}})
    assert len(hits) == 1 and "isn't registered in FL" in hits[0].prompt and hits[0].topic == "compliance"


def test_misrouted_item_trigger():
    team = [{"id": REP, "role": "sales_rep"}, {"id": AR, "role": "ar_specialist", "full_name": "Andy"},
            {"id": OWNER, "role": "owner"}]
    hits = triggers.misrouted_item(item_id="email-1", topic="receivables", received_by=team[0], team=team)
    assert hits[0].recipient_user_id == AR and "Pass it to Andy" in hits[0].prompt
    assert triggers.misrouted_item(item_id="e", topic="receivables", received_by=team[1], team=team) == []


# ─── Preparation uses the responder's own permitted tools ────────────────────

def test_prepare_refuses_tools_outside_responder_role(mock_adapter, db):
    out = run(prepare_answer(responder=actor(db, REP), topic="receivables", question="past due?",
                             adapter=mock_adapter, db=db))
    assert out.draft is None and out.sources[0]["status"] == "not_permitted_for_responder"
    out = run(prepare_answer(responder=actor(db, OWNER), topic="pay", question="?", adapter=mock_adapter, db=db))
    assert out.draft is None


def test_prepare_with_permitted_tool_uses_verified_output(mock_adapter, db):
    out = run(prepare_answer(responder=actor(db, AR), topic="receivables", question="Is Acme past due?",
                             adapter=mock_adapter, db=db))
    assert out.draft and out.draft.startswith("From verified records")
    assert out.sources[0]["tool"] == "inspect_ar_aging_and_collections"


# ─── Partners extension point ────────────────────────────────────────────────

def test_partners_not_supported():
    assert require_internal("internal") == "internal"
    with pytest.raises(PartnerSharingNotSupported):
        require_internal("partner")
    with pytest.raises(PartnerSharingNotSupported):
        resolve_partner_recipient()


# ─── Review fixes (PR #270) ──────────────────────────────────────────────────

def test_pricing_answers_never_carry_margin_tool_output(mock_adapter, db):
    from app.team_link.topics import TOPICS
    # Only the margins topic (never auto-shared by default) may use the margin tool.
    users = {k for k, t in TOPICS.items() if t.tool == "inspect_pricing_and_margin_benchmarks"}
    assert users == {"margins"}
    out = run(prepare_answer(responder=actor(db, OWNER), topic="pricing", question="What's our frontline price?",
                             adapter=mock_adapter, db=db))
    assert out.draft is None


def test_pricing_auto_rule_does_not_auto_deliver_margins(mock_adapter, db):
    svc.add_rule(db, actor(db, OWNER), requester_id=REP, topic="pricing")
    req = run(svc.create_request(db, actor(db, REP), responder_id=OWNER, question="What's the price list for Malbec?",
                                 topic="pricing", adapter=mock_adapter, now=NOW))
    assert req["status"] == "pending" and req.get("final_answer") is None
    assert "margin" not in repr(db.tables["team_link_requests"]).lower()


def test_person_off_overrides_topic_wide_rule(db, fake_prepare):
    me = actor(db, LOGISTICS)
    svc.add_rule(db, me, requester_id=None, topic="logistics")
    svc.turn_off_auto(db, me, scope="person", value=REP)
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", adapter=object(), now=NOW))
    assert req["status"] == "pending"
    # Other people still get the topic rule.
    req2 = run(svc.create_request(db, actor(db, REP2), responder_id=LOGISTICS, question="ETA?", adapter=object(), now=NOW))
    assert req2["status"] == "delivered"


def test_topic_off_overrides_person_wide_rule(db, fake_prepare):
    me = actor(db, LOGISTICS)
    svc.add_rule(db, me, requester_id=REP, topic=None)
    svc.turn_off_auto(db, me, scope="topic", value="logistics")
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="ETA?", adapter=object(), now=NOW))
    assert req["status"] == "pending" and fake_prepare == []


def test_older_pending_request_survives_long_handled_history(db):
    req = run(svc.create_request(db, actor(db, REP), responder_id=LOGISTICS, question="Old open ETA?", now=NOW))
    db.tables["team_link_requests"][0]["created_at"] = "2026-01-01T00:00:00+00:00"
    for i in range(60):
        r = run(svc.create_request(db, actor(db, REP2), responder_id=LOGISTICS, question=f"ETA {i}?", now=NOW))
        svc.decide(db, actor(db, LOGISTICS), r["id"], action="decline", now=NOW)
    inbox = svc.list_incoming(db, actor(db, LOGISTICS))
    assert [p["id"] for p in inbox["pending"]] == [req["id"]]
    assert len(inbox["handled"]) == 50
