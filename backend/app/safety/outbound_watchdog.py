"""Outbound watchdog — an independent second check before anything leaves.

Every outbound message or external action (email, SMS/WhatsApp, file share,
computer-use form submit) must pass ``OutboundWatchdog.check`` immediately
before delivery, *after* the PolicyEngine and human approval. The watchdog
deliberately shares no code path with those layers: its rules are small,
deterministic and local, so a bug or prompt-injection upstream cannot also
switch it off.

Rules (first failure wins, all reasons are recorded):

W1  kill switch: automation paused for the company or platform → block
W2  channel must be a known outbound channel
W3  an approval reference is required for every external send
W4  recipients must be present, well-formed and on the company's allowlist
    (exact address/phone or an allowed domain); internal team addresses are
    allowed. Allowlist unreadable → block (fail closed)
W5  financial data (amounts, invoices, balances, bank/routing numbers) to an
    external recipient requires an explicit financial-disclosure approval
W6  sensitive personal data (SSN, payment card numbers, IBAN, routing +
    account numbers) → always block
W7  attachments: dangerous file types, oversize, too many, or not scanned
    clean → block; spreadsheet/ledger-type attachments count as financial
W8  rate limit per company and channel per hour (counter unavailable →
    block)

Every verdict is written to the hash-chained ``action_log``.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

log = logging.getLogger(__name__)

CHANNELS = frozenset({"email", "sms", "whatsapp", "file_share", "computer_use_submit"})
RATE_LIMITS_PER_HOUR = {
    "email": 50, "sms": 30, "whatsapp": 30, "file_share": 20, "computer_use_submit": 10,
}
MAX_ATTACHMENTS = 5
MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024
BLOCKED_EXTENSIONS = frozenset({
    "exe", "bat", "cmd", "com", "js", "jse", "vbs", "vbe", "ps1", "msi", "scr",
    "jar", "sh", "dll", "lnk", "hta", "iso", "dmg", "app", "apk", "reg",
})
FINANCIAL_EXTENSIONS = frozenset({"xlsx", "xls", "xlsm", "csv", "qbo", "qbb", "iif", "ofx"})
FINANCIAL_NAME_HINTS = ("ledger", "payroll", "invoice", "aging", "balance", "statement",
                        "p&l", "pnl", "profit", "bank", "tax", "financial")

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)$")
_PHONE_RE = re.compile(r"^\+[1-9][0-9]{6,14}$")
_MONEY_RE = re.compile(
    r"(?:[$€£]\s?\d{1,3}(?:[,.]\d{3})*(?:[.,]\d{2})?|\b\d{1,3}(?:,\d{3})+(?:\.\d{2})?\s?(?:usd|eur|gbp|dollars)\b"
    r"|\b\d+(?:\.\d{2})?\s?(?:usd|eur|gbp|dollars)\b)",
    re.IGNORECASE,
)
_FIN_WORDS_RE = re.compile(
    r"\b(invoice|balance due|amount due|accounts receivable|accounts payable|ar aging|"
    r"ap aging|profit and loss|p&l|gross margin|payroll|bank statement|credit limit|"
    r"past due|remittance|wire transfer)\b",
    re.IGNORECASE,
)
_SSN_RE = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
_ROUTING_RE = re.compile(r"\b(?:routing|aba|account)\s*(?:number|no\.?|#)?\s*[:#]?\s*\d{6,17}\b",
                         re.IGNORECASE)


@dataclass(frozen=True)
class Attachment:
    filename: str
    size_bytes: int
    scan_status: str = "unscanned"  # "clean" | "infected" | "unscanned"
    contains_financial_data: bool = False


@dataclass(frozen=True)
class OutboundMessage:
    company_id: str
    channel: str
    recipients: tuple[str, ...]
    subject: str = ""
    body: str = ""
    attachments: tuple[Attachment, ...] = ()
    approval_id: Optional[str] = None
    financial_disclosure_approved: bool = False
    action_ref: Optional[str] = None  # draft / execution / session id
    actor: str = "system"


@dataclass
class WatchdogVerdict:
    allowed: bool
    rule: Optional[str] = None
    reasons: list[str] = field(default_factory=list)
    external_recipients: list[str] = field(default_factory=list)
    log_id: Optional[str] = None


class OutboundBlocked(RuntimeError):
    def __init__(self, verdict: WatchdogVerdict):
        self.verdict = verdict
        super().__init__(f"Outbound watchdog blocked delivery ({verdict.rule})")


@dataclass(frozen=True)
class Allowlist:
    addresses: frozenset[str]
    domains: frozenset[str]
    phones: frozenset[str]
    internal_addresses: frozenset[str]


def _luhn(number: str) -> bool:
    digits = [int(c) for c in number if c.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def contains_sensitive_pii(text: str) -> list[str]:
    found = []
    if _SSN_RE.search(text):
        found.append("social security number")
    if any(_luhn(m.group()) for m in _CARD_RE.finditer(text)):
        found.append("payment card number")
    if _IBAN_RE.search(text):
        found.append("IBAN")
    if _ROUTING_RE.search(text):
        found.append("bank routing/account number")
    return found


def contains_financial_data(text: str) -> bool:
    return bool(_MONEY_RE.search(text) or _FIN_WORDS_RE.search(text))


def _ext(filename: str) -> str:
    name = filename.rsplit("/", 1)[-1].lower()
    return name.rsplit(".", 1)[-1] if "." in name else ""


def load_allowlist(db: Any, company_id: str) -> Allowlist:
    """Load the company's recipient allowlist and team addresses (raises on failure)."""
    rows = (
        db.table("outbound_recipient_allowlist")
        .select("kind,value").eq("company_id", company_id).execute()
    ).data
    users = (
        db.table("users").select("email").eq("company_id", company_id).execute()
    ).data
    if not isinstance(rows, list) or not isinstance(users, list):
        raise RuntimeError("allowlist unreadable")
    addresses, domains, phones = set(), set(), set()
    for row in rows:
        kind, value = row.get("kind"), str(row.get("value") or "").strip().lower()
        if not value:
            continue
        if kind == "email":
            addresses.add(value)
        elif kind == "domain":
            domains.add(value.lstrip("@"))
        elif kind == "phone":
            phones.add(value)
    internal = {str(u.get("email") or "").strip().lower() for u in users if u.get("email")}
    return Allowlist(frozenset(addresses), frozenset(domains), frozenset(phones), frozenset(internal))


class RedisHourlyCounter:
    """Fixed-window per-hour counter in Redis."""

    def __init__(self, redis_client: Any = None):
        self._redis = redis_client

    def increment(self, key: str) -> int:
        if self._redis is None:
            from app.safety.kill_switch import _default_redis
            self._redis = _default_redis()
        import time
        window = int(time.time() // 3600)
        full = f"lionbi:outbound_rate:{key}:{window}"
        count = self._redis.incr(full)
        if count == 1:
            self._redis.expire(full, 3700)
        return int(count)


class OutboundWatchdog:
    def __init__(
        self,
        db: Any,
        *,
        kill_switch: Any = None,
        allowlist_loader: Callable[[Any, str], Allowlist] = load_allowlist,
        counter: Any = None,
        record: bool = True,
    ):
        self._db = db
        if kill_switch is None:
            from app.safety.kill_switch import KillSwitch
            kill_switch = KillSwitch(db)
        self._kill_switch = kill_switch
        self._allowlist_loader = allowlist_loader
        self._counter = counter or RedisHourlyCounter()
        self._record = record

    # ── Public ───────────────────────────────────────────────────────────────

    def check(self, msg: OutboundMessage) -> WatchdogVerdict:
        verdict = self._evaluate(msg)
        if self._record:
            verdict.log_id = self._record_verdict(msg, verdict)
        return verdict

    def enforce(self, msg: OutboundMessage) -> WatchdogVerdict:
        verdict = self.check(msg)
        if not verdict.allowed:
            raise OutboundBlocked(verdict)
        return verdict

    # ── Rules ────────────────────────────────────────────────────────────────

    def _evaluate(self, msg: OutboundMessage) -> WatchdogVerdict:
        def block(rule: str, *reasons: str) -> WatchdogVerdict:
            return WatchdogVerdict(False, rule, list(reasons))

        # W1 kill switch
        try:
            if self._kill_switch.is_paused(msg.company_id):
                return block("W1_kill_switch", "Automation is paused")
        except Exception:
            return block("W1_kill_switch", "Automation state unreadable")

        # W2 channel
        if msg.channel not in CHANNELS:
            return block("W2_channel", f"Unknown outbound channel '{msg.channel}'")

        # W3 approval
        if not msg.approval_id:
            return block("W3_approval", "No human approval is attached to this send")

        # W4 recipients
        if not msg.recipients:
            return block("W4_recipients", "No recipients")
        try:
            allow = self._allowlist_loader(self._db, msg.company_id)
        except Exception:
            return block("W4_recipients", "Recipient allowlist unreadable")
        external: list[str] = []
        for raw in msg.recipients:
            who = str(raw).strip().lower()
            if msg.channel in ("sms", "whatsapp"):
                if not _PHONE_RE.match(who):
                    return block("W4_recipients", f"Malformed phone number '{raw}'")
                if who not in allow.phones:
                    return block("W4_recipients", f"'{raw}' is not on the allowlist")
                external.append(who)
                continue
            if msg.channel == "computer_use_submit":
                # The "recipient" is the portal host; it must be an allowed domain.
                host = who.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
                if not host or not _domain_allowed(host, allow.domains):
                    return block("W4_recipients", f"Portal '{raw}' is not on the allowlist")
                external.append(host)
                continue
            match = _EMAIL_RE.match(who)
            if not match:
                return block("W4_recipients", f"Malformed address '{raw}'")
            if who in allow.internal_addresses:
                continue
            if who in allow.addresses or _domain_allowed(match.group(1), allow.domains):
                external.append(who)
                continue
            return block("W4_recipients", f"'{raw}' is not on the allowlist")

        text = f"{msg.subject}\n{msg.body}"

        # W6 sensitive PII — always blocked
        pii = contains_sensitive_pii(text)
        for att in msg.attachments:
            pii += contains_sensitive_pii(att.filename)
        if pii:
            return block("W6_pii", *[f"Contains {kind}" for kind in sorted(set(pii))])

        # W7 attachments
        if len(msg.attachments) > MAX_ATTACHMENTS:
            return block("W7_attachments", f"More than {MAX_ATTACHMENTS} attachments")
        financial_attachment = False
        for att in msg.attachments:
            ext = _ext(att.filename)
            if ext in BLOCKED_EXTENSIONS or not ext:
                return block("W7_attachments", f"File type not allowed: '{att.filename}'")
            if att.size_bytes <= 0 or att.size_bytes > MAX_ATTACHMENT_BYTES:
                return block("W7_attachments", f"Attachment size not allowed: '{att.filename}'")
            if att.scan_status != "clean":
                return block("W7_attachments", f"Attachment not scanned clean: '{att.filename}'")
            lowered = att.filename.lower()
            if (att.contains_financial_data or ext in FINANCIAL_EXTENSIONS
                    or any(h in lowered for h in FINANCIAL_NAME_HINTS)):
                financial_attachment = True

        # W5 financial data to externals
        if external and (financial_attachment or contains_financial_data(text)) \
                and not msg.financial_disclosure_approved:
            return block("W5_financial",
                         "Financial data to an outside recipient needs explicit approval")

        # W8 rate limit (last, so blocked sends don't consume quota)
        try:
            count = self._counter.increment(f"{msg.company_id}:{msg.channel}")
        except Exception:
            return block("W8_rate_limit", "Rate counter unavailable")
        if count > RATE_LIMITS_PER_HOUR[msg.channel]:
            return block("W8_rate_limit", f"Hourly {msg.channel} limit reached")

        return WatchdogVerdict(True, None, [], external)

    def _record_verdict(self, msg: OutboundMessage, verdict: WatchdogVerdict) -> Optional[str]:
        from app.actions.audit import log_action_sync

        payload = {
            "channel": msg.channel,
            "recipient_count": len(msg.recipients),
            "external_recipients": verdict.external_recipients,
            "attachment_count": len(msg.attachments),
            "approval_id": msg.approval_id,
            "action_ref": msg.action_ref,
            "rule": verdict.rule,
            "allowed": verdict.allowed,
        }
        try:
            return log_action_sync(
                self._db, company_id=msg.company_id, actor="outbound_watchdog",
                action_type=f"outbound_{msg.channel}"[:64], autonomy_level="control",
                payload=payload, status="approved" if verdict.allowed else "blocked",
                reason="; ".join(verdict.reasons) or "All outbound checks passed",
            )
        except Exception:
            log.error("Outbound watchdog verdict could not be recorded")
            if verdict.allowed:
                # An unrecorded send is not allowed: no audit, no delivery.
                verdict.allowed = False
                verdict.rule = "W0_audit"
                verdict.reasons = ["Verdict could not be recorded in the audit log"]
            return None


def _domain_allowed(domain: str, allowed: Iterable[str]) -> bool:
    domain = domain.lower().rstrip(".")
    for entry in allowed:
        entry = entry.lower().rstrip(".")
        if domain == entry or domain.endswith("." + entry):
            return True
    return False
