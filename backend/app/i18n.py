"""Small server-side language helpers for user-facing text.

Lion BI supports two languages: English (default) and Latin-American
business Spanish. Stored preferences use the display names "English" and
"Spanish" (the existing ``companies.preferred_language`` convention).

Language resolution for a signed-in person:
  1. the person's own ``users.preferred_language`` (if set),
  2. their company's ``companies.preferred_language``,
  3. English.

Every lookup here fails safe to English; a missing column or a database
error never blocks a request.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

ENGLISH = "English"
SPANISH = "Spanish"
SUPPORTED_LANGUAGES = (ENGLISH, SPANISH)

_ALIASES = {
    "english": ENGLISH,
    "en": ENGLISH,
    "en-us": ENGLISH,
    "inglés": ENGLISH,
    "ingles": ENGLISH,
    "spanish": SPANISH,
    "es": SPANISH,
    "es-419": SPANISH,
    "es-mx": SPANISH,
    "es-us": SPANISH,
    "español": SPANISH,
    "espanol": SPANISH,
}


def normalize_language(value: object, default: str | None = ENGLISH) -> str | None:
    """Map 'es', 'Español', 'spanish', ... to 'Spanish'; unknown -> default."""
    if not isinstance(value, str):
        return default
    return _ALIASES.get(value.strip().lower(), default)


def is_spanish(value: object) -> bool:
    return normalize_language(value) == SPANISH


def _first_value(db, table: str, column: str, row_id: str) -> str | None:
    try:
        res = db.table(table).select(column).eq("id", row_id).limit(1).execute()
        rows = getattr(res, "data", None) or []
        if rows and isinstance(rows[0], dict):
            return normalize_language(rows[0].get(column), default=None)
    except Exception as exc:  # missing column, network, fake test DB
        log.debug("Language lookup on %s skipped (%s)", table, type(exc).__name__)
    return None


def resolve_user_language(db, user: dict) -> str:
    """Return 'English' or 'Spanish' for this signed-in person. Never raises."""
    claimed = normalize_language(user.get("preferred_language"), default=None)
    if claimed:
        return claimed
    if db is None:
        return ENGLISH
    user_id = user.get("sub") or user.get("user_id")
    if isinstance(user_id, str) and user_id:
        found = _first_value(db, "users", "preferred_language", user_id)
        if found:
            return found
    company_id = user.get("company_id")
    if isinstance(company_id, str) and company_id:
        found = _first_value(db, "companies", "preferred_language", company_id)
        if found:
            return found
    return ENGLISH


# ── Text templates ───────────────────────────────────────────────────────────

_TEMPLATES: dict[str, dict[str, str]] = {
    "briefing.subject": {
        ENGLISH: "Good morning — your {company_name} briefing",
        SPANISH: "Buenos días — su resumen de {company_name}",
    },
    "compliance.critical.title": {
        ENGLISH: "Compliance alerts",
        SPANISH: "Alertas de cumplimiento",
    },
    "compliance.critical.part": {
        ENGLISH: "{count} critical",
        SPANISH: "{count} críticas",
    },
    "compliance.warning.part": {
        ENGLISH: "{count} warning",
        SPANISH: "{count} de advertencia",
    },
    "compliance.critical.body.one": {
        ENGLISH: "{parts} alert requires your attention.",
        SPANISH: "{parts}: una alerta requiere su atención.",
    },
    "compliance.critical.body.many": {
        ENGLISH: "{parts} alerts require your attention.",
        SPANISH: "{parts}: alertas que requieren su atención.",
    },
    "compliance.warning.title": {
        ENGLISH: "Compliance reminders",
        SPANISH: "Recordatorios de cumplimiento",
    },
    "compliance.warning.body.one": {
        ENGLISH: "{count} compliance item needs attention soon.",
        SPANISH: "{count} asunto de cumplimiento requiere atención pronto.",
    },
    "compliance.warning.body.many": {
        ENGLISH: "{count} compliance items need attention soon.",
        SPANISH: "{count} asuntos de cumplimiento requieren atención pronto.",
    },
    "alerts.none": {
        ENGLISH: "Proactive alerts: none active.",
        SPANISH: "Alertas proactivas: ninguna activa.",
    },
    "alerts.header": {
        ENGLISH: "Proactive alerts (duplicates merged, most severe first):",
        SPANISH: "Alertas proactivas (duplicados combinados, las más graves primero):",
    },
    "alerts.new": {
        ENGLISH: "NEW since the last briefing:",
        SPANISH: "NUEVAS desde el último resumen:",
    },
    "alerts.ongoing": {
        ENGLISH: "STILL OPEN (already reported, not yet resolved):",
        SPANISH: "SIGUEN ABIERTAS (ya reportadas, aún sin resolver):",
    },
    "alerts.omitted": {
        ENGLISH: "(+{count} more alerts not listed)",
        SPANISH: "(+{count} alertas más no listadas)",
    },
}


def t(key: str, language: object = ENGLISH, **params: object) -> str:
    """Translate ``key`` into ``language`` (English fallback) and format it."""
    lang = normalize_language(language) or ENGLISH
    entry = _TEMPLATES[key]
    template = entry.get(lang) or entry[ENGLISH]
    return template.format(**params) if params else template


def template_keys() -> dict[str, dict[str, str]]:
    """Read-only view for tests (every key must have both languages)."""
    return {k: dict(v) for k, v in _TEMPLATES.items()}
