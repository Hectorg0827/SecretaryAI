"""English / Spanish language support: resolution, templates, endpoints."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app import i18n
from app.i18n import normalize_language, resolve_user_language, t


class FakeQuery:
    def __init__(self, db, table):
        self.db, self.table, self.filters, self.payload = db, table, {}, None

    def select(self, *_a):
        return self

    def update(self, payload):
        self.payload = payload
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def limit(self, _n):
        return self

    def execute(self):
        if self.table in self.db.broken:
            raise RuntimeError("column does not exist")
        if self.payload is not None:
            self.db.updates.append((self.table, dict(self.filters), self.payload))
            return SimpleNamespace(data=[])
        # Apply the recorded filters, so a lookup with a wrong or missing
        # id/company_id filter returns nothing (or the wrong tenant) here too.
        rows = [row for row in self.db.rows.get(self.table, [])
                if all(row.get(k) == v for k, v in self.filters.items())]
        self.db.reads.append((self.table, dict(self.filters)))
        return SimpleNamespace(data=rows)


class FakeDB:
    def __init__(self, rows=None, broken=()):
        self.rows, self.broken, self.updates, self.reads = rows or {}, set(broken), [], []

    def table(self, name):
        return FakeQuery(self, name)


USER = {"sub": "user-1", "company_id": "co-1", "role": "sales_rep"}


@pytest.mark.parametrize("raw,expected", [
    ("es", "Spanish"), ("Español", "Spanish"), (" spanish ", "Spanish"),
    ("en", "English"), ("English", "English"), ("klingon", "English"), (None, "English"),
])
def test_normalize_language(raw, expected):
    assert normalize_language(raw) == expected


def test_user_choice_wins_over_company():
    db = FakeDB({"users": [{"id": "user-1", "company_id": "co-1", "preferred_language": "Spanish"}],
                 "companies": [{"id": "co-1", "preferred_language": "English"}]})
    assert resolve_user_language(db, USER) == "Spanish"


def test_company_language_used_when_user_has_none():
    db = FakeDB({"users": [{"id": "user-1", "company_id": "co-1", "preferred_language": None}],
                 "companies": [{"id": "co-1", "preferred_language": "Spanish"}]})
    assert resolve_user_language(db, USER) == "Spanish"


def test_user_lookup_is_tenant_scoped():
    # Same user id under another company must never be read for this tenant.
    db = FakeDB({"users": [{"id": "user-1", "company_id": "co-OTHER", "preferred_language": "Spanish"}],
                 "companies": [{"id": "co-1", "preferred_language": "English"},
                               {"id": "co-OTHER", "preferred_language": "Spanish"}]})
    assert resolve_user_language(db, USER) == "English"
    assert ("users", {"id": "user-1", "company_id": "co-1"}) in db.reads
    assert ("companies", {"id": "co-1"}) in db.reads
    # No authenticated company: no lookup at all.
    db2 = FakeDB({"users": [{"id": "user-1", "preferred_language": "Spanish"}]})
    assert resolve_user_language(db2, {"sub": "user-1"}) == "English"
    assert db2.reads == []


def test_lookup_failure_is_logged_as_warning(caplog):
    import logging
    caplog.set_level(logging.WARNING, logger="app.i18n")
    db = FakeDB(broken={"users"}, rows={"companies": [{"id": "co-1", "preferred_language": "Spanish"}]})
    assert resolve_user_language(db, USER) == "Spanish"
    assert "Language preference lookup on users failed (RuntimeError)" in caplog.text
    assert "column does not exist" not in caplog.text


def test_personal_language_ignores_company_default():
    from app.i18n import personal_language
    db = FakeDB({"users": [{"id": "user-1", "company_id": "co-1", "preferred_language": None}],
                 "companies": [{"id": "co-1", "preferred_language": "English"}]})
    assert personal_language(db, USER) is None
    db.rows["users"][0]["preferred_language"] = "Spanish"
    assert personal_language(db, USER) == "Spanish"


def test_transcribe_uses_saved_personal_language():

    from unittest.mock import MagicMock
    from app.api.chat import transcribe_audio

    class Upload:
        filename = "note.m4a"
        async def read(self, _n):
            return b"audio"

    create = AsyncMock(return_value=SimpleNamespace(text="hola"))
    client = MagicMock(return_value=SimpleNamespace(
        audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create))))
    db = FakeDB({"users": [{"id": "user-1", "company_id": "co-1", "preferred_language": "Spanish"}]})
    with patch("app.config.get_settings", return_value=SimpleNamespace(openai_api_key="sk-test")), \
         patch.dict("sys.modules", {"openai": SimpleNamespace(AsyncOpenAI=client)}):
        asyncio.run(transcribe_audio(Upload(), user=dict(USER), db=db))
        assert create.await_args.kwargs["language"] == "es"
        db.rows["users"][0]["preferred_language"] = None
        asyncio.run(transcribe_audio(Upload(), user=dict(USER), db=db))
        assert "language" not in create.await_args.kwargs



def test_resolution_fails_safe_to_english_when_column_missing():
    db = FakeDB(broken={"users", "companies"})
    assert resolve_user_language(db, USER) == "English"
    assert resolve_user_language(None, USER) == "English"


def test_every_template_has_english_and_spanish():
    for key, entry in i18n.template_keys().items():
        assert set(entry) == {"English", "Spanish"}, key
        assert entry["Spanish"].strip() and entry["Spanish"] != entry["English"], key


def test_briefing_subject_in_spanish():
    assert t("briefing.subject", "Spanish", company_name="Vinos SA") == (
        "Buenos días — su resumen de Vinos SA")
    assert t("briefing.subject", "English", company_name="Acme") == (
        "Good morning — your Acme briefing")


def test_alert_section_spanish_and_default_english():
    from app.scheduler.briefing_alerts import alerts_to_text
    result = {"new": [{"severity": "critical", "entity_name": "Malbec", "description": "x"}],
              "ongoing": [], "omitted_count": 2}
    es = alerts_to_text(result, "Spanish")
    assert "NUEVAS desde el último resumen:" in es
    assert "(+2 alertas más no listadas)" in es
    assert "NEW since the last briefing:" in alerts_to_text(result)
    assert alerts_to_text({}, "Spanish") == "Alertas proactivas: ninguna activa."


def test_compliance_push_follows_language():
    import tasks.compliance_alerts as module
    send = AsyncMock()
    with patch("app.api.notifications.send_push_notifications", send):
        asyncio.run(module._notify_compliance(object(), "co-1", 2, 1, language="Spanish"))
        asyncio.run(module._notify_compliance(object(), "co-1", 2, 1))
    es, en = send.await_args_list
    assert es.kwargs["title"] == "Alertas de cumplimiento"
    assert es.kwargs["body"] == "2 críticas, 1 de advertencia: alertas que requieren su atención."
    assert en.kwargs["title"] == "Compliance alerts"
    assert en.kwargs["body"] == "2 critical, 1 warning alerts require your attention."


def test_briefing_html_marks_language():
    from app.scheduler.morning_briefing import _prompt_language, briefing_html
    assert "lang='es'" in briefing_html("hola", "Spanish")
    assert "lang='en'" in briefing_html("hi")
    assert "Latin-American" in _prompt_language("Spanish")
    assert _prompt_language("English") == "English"


def test_language_endpoints_scope_update_to_own_row():
    from app.api.settings import LanguagePreference, get_my_language, update_my_language
    db = FakeDB({"users": [{"id": "user-1", "company_id": "co-1", "preferred_language": "Spanish"}]})
    assert asyncio.run(get_my_language(user=USER, db=db)) == {"preferred_language": "Spanish"}
    out = asyncio.run(update_my_language(LanguagePreference(preferred_language="es"),
                                         user=USER, db=db))
    assert out["preferred_language"] == "Spanish"
    assert db.updates == [("users", {"id": "user-1", "company_id": "co-1"},
                           {"preferred_language": "Spanish"})]


def test_language_endpoint_rejects_unknown_and_reports_save_failure():
    from app.api.settings import LanguagePreference, update_my_language
    with pytest.raises(ValidationError):
        LanguagePreference(preferred_language="French")
    with pytest.raises(HTTPException) as err:
        asyncio.run(update_my_language(LanguagePreference(preferred_language="English"),
                                       user={**USER, "company_id": "co-1\nFORGED"},
                                       db=FakeDB(broken={"users"})))
    assert err.value.status_code == 503


def test_language_update_failure_log_has_no_caller_values(caplog):
    import logging
    from app.api.settings import LanguagePreference, update_my_language
    caplog.set_level(logging.ERROR)
    with pytest.raises(HTTPException):
        asyncio.run(update_my_language(LanguagePreference(preferred_language="English"),
                                       user={**USER, "company_id": "co-CANARY"},
                                       db=FakeDB(broken={"users"})))
    assert "Language preference update failed (RuntimeError)" in caplog.text
    assert "co-CANARY" not in caplog.text
