"""Hostile inputs must not make the email/meeting-note parsers slow (CodeQL ReDoS)."""
import time

from app.communications.drafting import valid_recipient
from app.communications.followups import extract_followups


def _fast(fn, *args):
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start < 1.0


def test_valid_recipient_basic_cases():
    assert valid_recipient("buyer@example.com")
    assert valid_recipient(" maria.lopez@importadora.mx ")
    assert not valid_recipient("no-at-sign.example.com")
    assert not valid_recipient("two@@example.com")
    assert not valid_recipient("a@b")
    assert not valid_recipient("a b@example.com")
    assert not valid_recipient("<x>@example.com")
    assert not valid_recipient("x@example.")
    assert not valid_recipient("x@.com")


def test_valid_recipient_hostile_input_is_fast():
    hostile = "!@!." + "!." * 200
    assert _fast(valid_recipient, hostile)


def test_followup_markers_still_work():
    items = extract_followups("Action item: send Maria the price list\n- [ ] book the container", None)
    titles = [i.title for i in items]
    assert any("send Maria the price list" in t for t in titles)
    assert any("book the container" in t for t in titles)


def test_followup_hostile_spacing_is_fast():
    notes = "\n".join(["ai-" + " " * 20000 + "x", " " * 20000 + "[ ]" + " " * 20000])
    assert _fast(extract_followups, notes, None)
