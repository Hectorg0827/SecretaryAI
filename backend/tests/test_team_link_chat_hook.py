"""Lola chat proposes a Team Link ask only when the user's role can't see the data."""
from unittest.mock import MagicMock

from app.team_link.chat_hook import team_link_chat_suggestion
from team_link_fakes import LOGISTICS, REP, jwt_user, seeded_db


def test_rep_gets_ask_offer_for_arrival_question():
    db = seeded_db()
    offer = team_link_chat_suggestion(db, jwt_user(db, REP), "When does the Rioja container arrive?")
    assert offer["topic"] == "logistics"
    assert offer["candidates"][0]["prompt"] == "Ask Maria Lopez (logistics)?"
    assert "team_link_requests" not in db.tables  # proposes only, never sends


def test_no_offer_when_user_can_answer_or_topic_blocked_or_general():
    db = seeded_db()
    assert team_link_chat_suggestion(db, jwt_user(db, LOGISTICS), "When does it arrive?") is None
    assert team_link_chat_suggestion(db, jwt_user(db, REP), "What is Rita's commission?") is None
    assert team_link_chat_suggestion(db, jwt_user(db, REP), "Good morning Lola") is None


def test_hook_fails_closed_without_breaking_chat():
    assert team_link_chat_suggestion(MagicMock(), {"sub": REP, "company_id": "x"}, "ETA?") is None
    db = seeded_db()
    db.fail_tables.add("users")
    assert team_link_chat_suggestion(db, jwt_user(seeded_db(), REP), "When does it arrive?") is None
