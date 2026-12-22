"""In-memory Supabase stand-in for alert delivery tests (supports unique keys)."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

UNIQUE = {
    "alert_deliveries": ("company_id", "user_id", "channel", "idempotency_key"),
    "alert_contact_points": ("company_id", "user_id", "channel"),
    "alert_channel_preferences": ("company_id", "user_id"),
}


class UniqueViolation(Exception):
    code = "23505"


class Query:
    def __init__(self, db, name):
        self.db, self.name = db, name
        self.filters, self.op, self.payload = [], "select", None
        self._order, self._limit, self.on_conflict = None, None, None

    # builders
    def select(self, *_a, **_k):
        self.op = "select"
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def upsert(self, payload, on_conflict=None, **_):
        self.op, self.payload, self.on_conflict = "upsert", payload, on_conflict
        return self

    def delete(self):
        self.op = "delete"
        return self

    def eq(self, f, v):
        self.filters.append(lambda r, f=f, v=v: r.get(f) == v)
        return self

    def in_(self, f, vs):
        vs = list(vs)
        self.filters.append(lambda r, f=f: r.get(f) in vs)
        return self

    def is_(self, f, v):
        assert v == "null"
        self.filters.append(lambda r, f=f: r.get(f) is None)
        return self

    def gte(self, f, v):
        self.filters.append(lambda r, f=f, v=v: r.get(f) is not None and str(r.get(f)) >= str(v))
        return self

    def lte(self, f, v):
        self.filters.append(lambda r, f=f, v=v: r.get(f) is not None and str(r.get(f)) <= str(v))
        return self

    def order(self, field, desc=False):
        self._order = (field, desc)
        return self

    def limit(self, n):
        self._limit = n
        return self

    def _match(self):
        return [r for r in self.db.tables.setdefault(self.name, []) if all(f(r) for f in self.filters)]

    def execute(self):
        self.db.calls.append((self.name, self.op))
        if self.name in self.db.fail_tables:
            raise RuntimeError("db down")
        table = self.db.tables.setdefault(self.name, [])
        if self.op == "select":
            found = self._match()
            if self._order:
                found.sort(key=lambda r: str(r.get(self._order[0]) or ""), reverse=self._order[1])
            if self._limit is not None:
                found = found[: self._limit]
            return SimpleNamespace(data=[dict(r) for r in found])
        if self.op == "insert":
            row = dict(self.payload)
            row.setdefault("id", str(uuid.uuid4()))
            keys = UNIQUE.get(self.name)
            if keys and any(all(r.get(k) == row.get(k) for k in keys) for r in table):
                raise UniqueViolation("duplicate key value violates unique constraint (23505)")
            table.append(row)
            return SimpleNamespace(data=[dict(row)])
        if self.op == "upsert":
            row = dict(self.payload)
            keys = tuple(self.on_conflict.split(",")) if self.on_conflict else UNIQUE[self.name]
            for existing in table:
                if all(existing.get(k) == row.get(k) for k in keys):
                    existing.update(row)
                    return SimpleNamespace(data=[dict(existing)])
            row.setdefault("id", str(uuid.uuid4()))
            table.append(row)
            return SimpleNamespace(data=[dict(row)])
        if self.op == "update":
            found = self._match()
            for r in found:
                r.update(self.payload)
            return SimpleNamespace(data=[dict(r) for r in found])
        if self.op == "delete":
            found = self._match()
            self.db.tables[self.name] = [r for r in table if r not in found]
            return SimpleNamespace(data=found)
        raise AssertionError(self.op)


class FakeDB:
    def __init__(self, tables=None):
        self.tables = {k: [dict(r) for r in v] for k, v in (tables or {}).items()}
        self.calls = []
        self.fail_tables = set()

    def table(self, name):
        return Query(self, name)


def settings(**overrides):
    base = dict(
        secret_key="test-secret-key-32-chars-long!!x",
        secretaryai_push_delivery_enabled=False,
        email_alerts_enabled=False, resend_api_key="", sendgrid_api_key="",
        sms_alerts_enabled=False, whatsapp_alerts_enabled=False, whatsapp_alert_provider="twilio",
        telegram_alerts_enabled=False,
        twilio_account_sid="", twilio_auth_token="", twilio_sms_from="", twilio_whatsapp_from="",
        twilio_whatsapp_alert_content_sid="", twilio_whatsapp_code_content_sid="",
        meta_whatsapp_access_token="", meta_whatsapp_phone_number_id="", meta_whatsapp_app_secret="",
        meta_whatsapp_verify_token="", meta_whatsapp_alert_template="", meta_whatsapp_code_template="",
        meta_whatsapp_graph_version="v21.0",
        telegram_bot_token="", telegram_bot_username="", telegram_webhook_secret="",
        alert_webhook_base_url="", alert_user_channel_max_per_hour=10, alert_company_text_max_per_hour=200,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


TWILIO_ON = dict(
    sms_alerts_enabled=True, whatsapp_alerts_enabled=True,
    twilio_account_sid="AC123", twilio_auth_token="twilio-token", twilio_sms_from="+13055550100",
    twilio_whatsapp_from="+13055550101",
    twilio_whatsapp_alert_content_sid="HXalert", twilio_whatsapp_code_content_sid="HXcode",
)
TELEGRAM_ON = dict(
    telegram_alerts_enabled=True, telegram_bot_token="123:abc", telegram_bot_username="LionBIAlertsBot",
    telegram_webhook_secret="tg-secret",
)
