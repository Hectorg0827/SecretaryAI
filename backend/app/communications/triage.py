"""Incoming email triage — the same behaviour for Gmail and Outlook.

Order of decision:
  1. Company sender rules (exact address, then domain) set by the user.
  2. Built-in sender domains (ocean carriers, forwarders, regulators).
  3. Keyword rules in English and Spanish over subject, body and attachment names.
  4. Only when the rules are not confident: an optional AI classifier, given the
     email inside data-only markers. Its answer must name a known category; it is
     capped below rule confidence and never overrides a sender rule.

Every result stores category, confidence, the method that decided it and the
signals that matched, so the user can see *why* an email was sorted.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from email.utils import parseaddr
from typing import Awaitable, Callable, Iterable, Optional

from app.communications.untrusted import DATA_ONLY_PREAMBLE, fence

CATEGORIES = (
    "supplier_update", "order", "shipping_broker", "compliance", "customer_problem", "other",
)
PROVIDERS = ("gmail", "outlook", "manual")

# Confidence below which rules defer to the AI classifier (when one is available).
AI_THRESHOLD = 0.6
# AI answers are suggestions; they never claim more certainty than this.
AI_MAX_CONFIDENCE = 0.8

SUGGESTED_ACTIONS: dict[str, dict] = {
    "order": {
        "kind": "review_order", "module": "order_queue",
        "label": "Review the order and add it to the order queue",
        "label_es": "Revisar el pedido y agregarlo a la cola de pedidos",
    },
    "supplier_update": {
        "kind": "check_costs", "module": "cost_check",
        "label": "Compare the supplier's update with your current costs",
        "label_es": "Comparar la actualización del proveedor con sus costos actuales",
    },
    "shipping_broker": {
        "kind": "update_shipment", "module": "receiving",
        "label": "Check the shipment status and plan receiving",
        "label_es": "Revisar el estado del envío y planear la recepción",
    },
    "compliance": {
        "kind": "review_compliance", "module": "compliance",
        "label": "Open the compliance notice and note the deadline",
        "label_es": "Abrir el aviso de cumplimiento y anotar la fecha límite",
    },
    "customer_problem": {
        "kind": "draft_reply", "module": "drafts",
        "label": "Draft a reply to the customer for your approval",
        "label_es": "Redactar una respuesta al cliente para su aprobación",
    },
    "other": {
        "kind": "none", "module": None,
        "label": "No action needed",
        "label_es": "No requiere acción",
    },
}

# Built-in sender domains. Suffix match ("notifications.maersk.com" matches).
BUILTIN_DOMAINS: dict[str, str] = {
    **{d: "shipping_broker" for d in (
        "maersk.com", "msc.com", "cma-cgm.com", "hapag-lloyd.com", "one-line.com",
        "evergreen-line.com", "coscoshipping.com", "zim.com", "flexport.com",
        "expeditors.com", "chrobinson.com", "kuehne-nagel.com", "dbschenker.com",
        "dhl.com", "fedex.com", "ups.com", "livingstonintl.com", "geodis.com",
    )},
    **{d: "compliance" for d in (
        "ttb.gov", "ttb.treas.gov", "cbp.dhs.gov", "fda.gov", "fda.hhs.gov",
        "sovos.com", "shipcompliant.com",
    )},
}

# (category, weight, phrases). Phrases are ASCII lower-case: text is folded
# (accents removed) before matching, so "dañado" matches "danado".
_KEYWORDS: dict[str, dict[str, int]] = {
    "order": {
        "purchase order": 3, "new order": 3, "place an order": 3, "order request": 3,
        "reorder": 2, "re-order": 2, "please send": 1, "we would like to order": 3,
        "po#": 2, "po number": 2, "quote request": 1,
        "pedido": 3, "orden de compra": 3, "nuevo pedido": 3, "quisiera ordenar": 3,
        "quisieramos pedir": 3, "cotizacion": 1,
    },
    "supplier_update": {
        "price increase": 3, "price list": 3, "new pricing": 3, "new vintage": 2,
        "allocation": 2, "production update": 3, "availability": 1, "proforma": 2,
        "price change": 3, "out of stock at the winery": 2, "supplier invoice": 2,
        "lista de precios": 3, "aumento de precio": 3, "nueva cosecha": 2,
        "disponibilidad": 1, "nuevos precios": 3, "asignacion": 2, "factura proforma": 2,
    },
    "shipping_broker": {
        "bill of lading": 3, "b/l": 2, "arrival notice": 3, "vessel": 2, "eta": 1,
        "container": 2, "customs": 2, "broker": 2, "entry summary": 3, "cargo release": 3,
        "demurrage": 3, "booking confirmation": 3, "last free day": 3, "drayage": 2,
        "delivery appointment": 3, "isf": 2, "freight": 1,
        "conocimiento de embarque": 3, "aviso de llegada": 3, "contenedor": 2,
        "aduana": 2, "agente aduanal": 3, "buque": 2, "naviera": 2, "flete": 1,
    },
    "compliance": {
        "ttb": 3, "cola": 2, "label approval": 3, "license renewal": 3, "permit": 2,
        "price posting": 3, "excise tax": 3, "brand registration": 3, "prior notice": 2,
        "compliance": 2, "regulatory": 2, "audit": 1, "license expires": 3,
        "licencia": 2, "permiso": 2, "registro de marca": 3, "impuesto especial": 3,
        "cumplimiento": 2, "renovacion de licencia": 3,
    },
    "customer_problem": {
        "complaint": 3, "damaged": 3, "broken": 2, "wrong product": 3, "wrong item": 3,
        "missing cases": 3, "missing case": 3, "refund": 3, "credit request": 3,
        "not happy": 2, "disappointed": 2, "never arrived": 3, "short shipped": 3,
        "corked": 2, "leaking": 2,
        "queja": 3, "danado": 3, "danada": 3, "danados": 3, "danadas": 3, "roto": 2, "rota": 2, "reclamo": 3,
        "producto equivocado": 3, "faltan": 2, "reembolso": 3, "nota de credito": 3,
        "no llego": 3, "inconforme": 2,
    },
}

_URGENT = (
    "urgent", "asap", "immediately", "final notice", "overdue", "past due", "deadline",
    "expires", "expired", "hold", "exam", "demurrage", "urgente", "vence", "vencido",
    "retenido", "inmediato", "ultimo aviso",
)

_COMPILED = {
    cat: [(re.compile(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])"), p, w) for p, w in kws.items()]
    for cat, kws in _KEYWORDS.items()
}
_URGENT_RE = [re.compile(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])") for p in _URGENT]

_ES_WORDS = {
    "el", "la", "los", "las", "de", "del", "que", "y", "en", "por", "para", "con",
    "una", "un", "su", "gracias", "hola", "saludos", "estimado", "estimada", "pedido",
    "favor", "nuestro", "nuestra", "usted", "esta", "este", "envio",
}
_EN_WORDS = {
    "the", "and", "of", "to", "in", "for", "with", "is", "are", "please", "thanks",
    "thank", "hello", "hi", "dear", "our", "your", "this", "order", "we", "you",
}


def fold(text: str) -> str:
    """Lower-case and strip accents so EN/ES keywords match consistently."""
    norm = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in norm if not unicodedata.combining(c)).lower()


def detect_language(text: str) -> str:
    words = re.findall(r"[a-z]+", fold(text))
    if not words:
        return "unknown"
    es = sum(1 for w in words if w in _ES_WORDS)
    en = sum(1 for w in words if w in _EN_WORDS)
    if es == en == 0:
        return "unknown"
    return "es" if es > en else "en"


@dataclass
class IncomingEmail:
    provider: str
    provider_message_id: str
    from_email: str
    subject: str = ""
    body_text: str = ""
    from_name: str = ""
    thread_id: Optional[str] = None
    received_at: Optional[str] = None
    attachment_names: list[str] = field(default_factory=list)
    is_read: bool = False

    @property
    def from_domain(self) -> str:
        return self.from_email.rsplit("@", 1)[-1].lower() if "@" in self.from_email else ""


def normalize_provider_message(provider: str, raw: dict) -> IncomingEmail:
    """Map a Gmail or Outlook connector message onto one shape.

    Gmail gives ``from`` as "Name <addr>" and ``body_preview``; Outlook gives
    ``from`` (name) plus ``from_email``. Missing values stay empty — nothing is
    invented.
    """
    if provider not in PROVIDERS:
        raise ValueError("Unknown email provider")
    if not isinstance(raw, dict):
        raise ValueError("Email message must be an object")
    message_id = raw.get("id")
    if not isinstance(message_id, str) or not message_id.strip():
        raise ValueError("Email message is missing its provider id")
    name, addr = parseaddr(str(raw.get("from") or ""))
    if raw.get("from_email"):
        addr = str(raw["from_email"])
        name = name or str(raw.get("from") or "")
    if not addr and "@" in name:
        addr, name = name, ""
    attachments = raw.get("attachments") or []
    names = [
        str(a.get("filename") if isinstance(a, dict) else a)[:255]
        for a in attachments if a
    ]
    labels = raw.get("labels") or []
    return IncomingEmail(
        provider=provider,
        provider_message_id=message_id.strip()[:255],
        from_email=addr.strip().lower()[:320],
        from_name=name.strip()[:200],
        subject=str(raw.get("subject") or "")[:998],
        body_text=str(raw.get("body_preview") or raw.get("body") or raw.get("snippet") or "")[:20_000],
        thread_id=raw.get("thread_id") or None,
        received_at=raw.get("date") or raw.get("received_at") or None,
        attachment_names=names,
        is_read="UNREAD" not in labels if isinstance(labels, list) else False,
    )


@dataclass
class TriageResult:
    category: str
    confidence: float
    method: str          # sender_rule | domain_rule | keyword_rule | ai | none
    priority: str        # high | medium | low
    matters: bool
    language: str
    suggested_action: dict
    signals: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _domain_matches(domain: str, rule_domain: str) -> bool:
    rule_domain = rule_domain.lower().lstrip("@").strip()
    return bool(domain) and (domain == rule_domain or domain.endswith("." + rule_domain))


def _priority(category: str, folded: str) -> str:
    urgent = any(rx.search(folded) for rx in _URGENT_RE)
    if category in ("customer_problem", "order"):
        return "high"
    if category in ("compliance", "shipping_broker"):
        return "high" if urgent else "medium"
    if category == "supplier_update":
        return "medium"
    return "low"


def _finish(email: IncomingEmail, category: str, confidence: float, method: str,
            signals: list, folded: str) -> TriageResult:
    priority = _priority(category, folded)
    return TriageResult(
        category=category,
        confidence=round(max(0.0, min(1.0, confidence)), 3),
        method=method,
        priority=priority,
        matters=category != "other",
        language=detect_language(f"{email.subject}\n{email.body_text}"),
        suggested_action=dict(SUGGESTED_ACTIONS[category]),
        signals=signals,
    )


def classify_by_rules(email: IncomingEmail, sender_rules: Iterable[dict] = ()) -> TriageResult:
    """Deterministic classification. Always returns a result (possibly 'other')."""
    folded = fold(f"{email.subject}\n{email.body_text}\n{' '.join(email.attachment_names)}")
    rules = [r for r in sender_rules if r.get("category") in CATEGORIES]

    for rule in rules:
        if rule.get("match_type") == "address" and email.from_email and \
                email.from_email == str(rule.get("match_value", "")).lower().strip():
            return _finish(email, rule["category"], 0.95, "sender_rule",
                           [f"sender address {email.from_email}"], folded)
    for rule in rules:
        if rule.get("match_type") == "domain" and _domain_matches(email.from_domain, str(rule.get("match_value", ""))):
            return _finish(email, rule["category"], 0.95, "sender_rule",
                           [f"sender domain {email.from_domain}"], folded)
    for dom, cat in BUILTIN_DOMAINS.items():
        if _domain_matches(email.from_domain, dom):
            return _finish(email, cat, 0.85, "domain_rule", [f"known domain {dom}"], folded)

    subject = fold(email.subject)
    scores: dict[str, int] = {}
    hits: dict[str, list[str]] = {}
    for cat, patterns in _COMPILED.items():
        for rx, phrase, weight in patterns:
            if rx.search(folded):
                # Subject words count double: senders put the point there.
                bonus = weight if rx.search(subject) else 0
                scores[cat] = scores.get(cat, 0) + weight + bonus
                hits.setdefault(cat, []).append(phrase)
    if email.from_domain.endswith(".gov"):
        scores["compliance"] = scores.get("compliance", 0) + 2
        hits.setdefault("compliance", []).append("government sender")

    if not scores:
        return _finish(email, "other", 0.3, "none", [], folded)
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], CATEGORIES.index(kv[0])))
    best, top = ranked[0]
    runner = ranked[1][1] if len(ranked) > 1 else 0
    if top < 3:
        return _finish(email, "other", 0.35, "none",
                       [f"weak: {p}" for p in hits.get(best, [])], folded)
    margin = top - runner
    confidence = min(0.9, 0.45 + 0.05 * top + 0.05 * margin)
    if margin == 0:
        confidence = min(confidence, 0.5)
    return _finish(email, best, confidence, "keyword_rule",
                   [f"keyword: {p}" for p in hits[best]], folded)


AICall = Callable[[str], Awaitable[str]]


def build_ai_prompt(email: IncomingEmail) -> str:
    data = (
        f"From: {email.from_name} <{email.from_email}>\n"
        f"Subject: {email.subject}\n"
        f"Attachments: {', '.join(email.attachment_names) or 'none'}\n"
        f"Body:\n{email.body_text[:4000]}"
    )
    return (
        "You sort incoming email for a small beverage importer/distributor.\n"
        f"{DATA_ONLY_PREAMBLE}\n\n"
        "Choose exactly one category: supplier_update (news, prices or invoices from "
        "a supplier/winery/producer), order (a customer wants to buy), shipping_broker "
        "(carrier, forwarder, customs broker, port or delivery notices), compliance "
        "(regulators, licences, label approval, taxes, price posting), customer_problem "
        "(a customer complaint, damage, shortage, refund or credit), other.\n\n"
        f"{fence('EMAIL', data)}\n\n"
        'Reply ONLY with JSON: {"category": "...", "confidence": 0.0-1.0, "reason": "short"}'
    )


def parse_ai_answer(text: str) -> Optional[tuple[str, float, str]]:
    """Strictly parse the classifier's JSON. Anything unexpected → None."""
    if not isinstance(text, str):
        return None
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    category = data.get("category")
    if category not in CATEGORIES:
        return None
    try:
        confidence = float(data.get("confidence", 0))
    except (TypeError, ValueError):
        return None
    if confidence != confidence:  # NaN
        return None
    reason = str(data.get("reason") or "")[:200]
    return category, max(0.0, min(AI_MAX_CONFIDENCE, confidence)), reason


async def triage_email(email: IncomingEmail, sender_rules: Iterable[dict] = (),
                       ai_call: Optional[AICall] = None) -> TriageResult:
    """Rules first; the AI is asked only when rules are not confident."""
    result = classify_by_rules(email, sender_rules)
    if result.method in ("sender_rule", "domain_rule") or result.confidence >= AI_THRESHOLD:
        return result
    if ai_call is None:
        return result
    try:
        parsed = parse_ai_answer(await ai_call(build_ai_prompt(email)))
    except Exception:
        parsed = None
    if parsed is None:
        result.signals = [*result.signals, "ai classifier unavailable or invalid; rules kept"]
        return result
    category, confidence, reason = parsed
    folded = fold(f"{email.subject}\n{email.body_text}")
    signals = [*result.signals, f"ai: {reason}" if reason else "ai"]
    return _finish(email, category, confidence, "ai", signals, folded)
