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


def _first_value(db, table: str, column: str, filters: dict[str, str]) -> str | None:
    """Read one language column. Lookup failures are logged (class name only)
    at WARNING so operators can see them; callers still fall back safely."""
    try:
        query = db.table(table).select(column)
        for key, value in filters.items():
            query = query.eq(key, value)
        res = query.limit(1).execute()
        rows = getattr(res, "data", None) or []
        if rows and isinstance(rows[0], dict):
            return normalize_language(rows[0].get(column), default=None)
    except Exception as exc:  # missing column, network, fake test DB
        log.warning("Language preference lookup on %s failed (%s); using fallback",
                    table, type(exc).__name__)
    return None


def personal_language(db, user: dict) -> str | None:
    """The person's own saved choice (token claim or users row), else None.

    Used where "no preference" must stay distinguishable, e.g. speech-to-text
    keeps automatic language detection unless the person chose a language.
    The users row is read only by (id, company_id).
    """
    claimed = normalize_language(user.get("preferred_language"), default=None)
    if claimed:
        return claimed
    company_id = user.get("company_id")
    user_id = user.get("sub") or user.get("user_id")
    if (db is None or not isinstance(company_id, str) or not company_id
            or not isinstance(user_id, str) or not user_id):
        return None
    return _first_value(db, "users", "preferred_language",
                        {"id": user_id, "company_id": company_id})


def resolve_user_language(db, user: dict) -> str:
    """Return 'English' or 'Spanish' for this signed-in person. Never raises.

    Both lookups are scoped to the authenticated company: the person's row is
    read only by (id, company_id), the company row only by its own id.
    """
    claimed = normalize_language(user.get("preferred_language"), default=None)
    if claimed:
        return claimed
    if db is None:
        return ENGLISH
    company_id = user.get("company_id")
    if not isinstance(company_id, str) or not company_id:
        return ENGLISH
    user_id = user.get("sub") or user.get("user_id")
    if isinstance(user_id, str) and user_id:
        found = _first_value(db, "users", "preferred_language",
                             {"id": user_id, "company_id": company_id})
        if found:
            return found
    found = _first_value(db, "companies", "preferred_language", {"id": company_id})
    if found:
        return found
    return ENGLISH


# ── Text templates ───────────────────────────────────────────────────────────

_TEMPLATES: dict[str, dict[str, str]] = {
    "ai.unavailable": {
        ENGLISH: "I can't answer right now because the AI services aren't responding. "
                 "Your dashboard, reports and records still work. Please try again in a few minutes.",
        SPANISH: "No puedo responder en este momento porque los servicios de IA no responden. "
                 "Su panel, informes y registros siguen funcionando. Intente de nuevo en unos minutos.",
    },
    "ai.limit_reached": {
        ENGLISH: "Lola's AI allowance for this month is used up, so I can't answer questions right now. "
                 "Your dashboard, reports and records still work as usual. "
                 "The allowance starts again on the 1st. To raise it sooner, ask your account owner.",
        SPANISH: "La cuota de IA de Lola para este mes se agotó, así que no puedo responder preguntas por ahora. "
                 "Su panel, informes y registros siguen funcionando como siempre. "
                 "La cuota se renueva el día 1. Para aumentarla antes, hable con el dueño de la cuenta.",
    },
    "briefing.subject": {
        ENGLISH: "Good morning — your {company_name} briefing",
        SPANISH: "Buenos días — su resumen de {company_name}",
    },
    "briefing.email.hello": {
        ENGLISH: "Good morning",
        SPANISH: "Buenos días",
    },
    "briefing.email.sales_30": {
        ENGLISH: "30-day sales",
        SPANISH: "Ventas, 30 días",
    },
    "briefing.email.vs_last_year": {
        ENGLISH: "{change} vs last year",
        SPANISH: "{change} vs. año anterior",
    },
    "briefing.email.no_last_year": {
        ENGLISH: "No comparison yet",
        SPANISH: "Sin comparación",
    },
    "briefing.email.overdue": {
        ENGLISH: "Overdue",
        SPANISH: "Vencido",
    },
    "briefing.email.invoices": {
        ENGLISH: "{count} invoices",
        SPANISH: "{count} facturas",
    },
    "briefing.email.low_stock": {
        ENGLISH: "Low stock",
        SPANISH: "Existencias bajas",
    },
    "briefing.email.urgent": {
        ENGLISH: "{count} urgent",
        SPANISH: "{count} urgentes",
    },
    "briefing.email.notes": {
        ENGLISH: "What Lola sees today",
        SPANISH: "Lo que Lola ve hoy",
    },
    "briefing.email.sales_chart": {
        ENGLISH: "Sales: this year vs last year",
        SPANISH: "Ventas: este período vs. año anterior",
    },
    "briefing.email.sales_chart_note": {
        ENGLISH: "Last 6 full months, each against the same month a year earlier",
        SPANISH: "Últimos 6 meses completos, cada uno contra el mismo mes del año anterior",
    },
    "briefing.email.this_year": {
        ENGLISH: "Latest",
        SPANISH: "Reciente",
    },
    "briefing.email.last_year": {
        ENGLISH: "A year earlier",
        SPANISH: "Un año antes",
    },
    "briefing.email.call_first": {
        ENGLISH: "Who to call first",
        SPANISH: "A quién llamar primero",
    },
    "briefing.email.call_first_note": {
        ENGLISH: "Largest overdue balances: {shown} of {total} customers",
        SPANISH: "Mayores saldos vencidos: {shown} de {total} clientes",
    },
    "briefing.email.days_late": {
        ENGLISH: "Oldest invoice {days} days late",
        SPANISH: "Factura más antigua: {days} días de atraso",
    },
    "briefing.email.stock": {
        ENGLISH: "Stock running out",
        SPANISH: "Productos por agotarse",
    },
    "briefing.email.stock_note": {
        ENGLISH: "Weeks of supply left. A full bar is {weeks} weeks or more.",
        SPANISH: "Semanas de existencias. La barra llena es {weeks} semanas o más.",
    },
    "briefing.email.weeks": {
        ENGLISH: "{weeks} weeks",
        SPANISH: "{weeks} semanas",
    },
    "briefing.email.stock_low": {
        ENGLISH: "Low",
        SPANISH: "Bajo",
    },
    "briefing.email.stock_out": {
        ENGLISH: "Out of stock",
        SPANISH: "Agotado",
    },
    "briefing.email.more": {
        ENGLISH: "And {count} more in Lion BI",
        SPANISH: "Y {count} más en Lion BI",
    },
    "briefing.email.open": {
        ENGLISH: "Open Lion BI",
        SPANISH: "Abrir Lion BI",
    },
    "briefing.email.footer": {
        ENGLISH: "From QuickBooks, read this morning; not reconciled. Sales are before tax and after returns. Sent by Lola, Lion BI.",
        SPANISH: "Datos de QuickBooks leídos esta mañana, sin conciliar. Ventas antes de impuestos y después de devoluciones. Enviado por Lola, Lion BI.",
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
    "cash.low.title": {
        ENGLISH: "Cash is running low",
        SPANISH: "El efectivo está bajo",
    },
    "cash.low.body": {
        ENGLISH: "Cash in the bank is {currency} {cash}, below your {currency} {threshold} "
                 "minimum (QuickBooks bank balances, {as_of}).",
        SPANISH: "El efectivo en bancos es {currency} {cash}, por debajo de su mínimo de "
                 "{currency} {threshold} (saldos bancarios de QuickBooks, {as_of}).",
    },
    "cash.low.held": {
        ENGLISH: "Cash is below your minimum. Open Lion BI to see the details.",
        SPANISH: "El efectivo está por debajo de su mínimo. Abra Lion BI para ver los detalles.",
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
    # Short SMS / WhatsApp texts (alert_delivery.company_alerts).
    "text.briefing.title": {
        ENGLISH: "Morning briefing ready",
        SPANISH: "Su resumen matutino está listo",
    },
    "text.briefing.body": {
        ENGLISH: "Stock alerts: {new} new, {ongoing} still open. Full briefing in Lion BI.",
        SPANISH: "Alertas de inventario: {new} nuevas, {ongoing} siguen abiertas. "
                 "Resumen completo en Lion BI.",
    },
    "text.briefing.body_plain": {
        ENGLISH: "Your full briefing is in Lion BI.",
        SPANISH: "Su resumen completo está en Lion BI.",
    },
    "text.stock.title": {
        ENGLISH: "Stock alert",
        SPANISH: "Alerta de inventario",
    },
    "text.stock.body": {
        ENGLISH: "{critical} critically low, {low} low. {names}",
        SPANISH: "{critical} en nivel crítico, {low} en nivel bajo. {names}",
    },
    "text.stock.more": {
        ENGLISH: "+{count} more",
        SPANISH: "+{count} más",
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
