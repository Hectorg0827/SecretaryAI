"""The morning email's design.

Mail apps remove scripts, SVG and style sheets, so the charts are plain tables
with colored cells and every style is inline. They also work with images off.
"""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from html import escape

from app.i18n import ENGLISH, SPANISH, normalize_language, t

INK, MUTED, LINE, CANVAS = "#101828", "#475467", "#e4e7ec", "#f2f4f7"
NAVY, BLUE, GRAY = "#0f1648", "#2457e6", "#98a2b3"
GOOD, WARN, BAD = "#067647", "#b54708", "#b42318"
FONT = "font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;"
CHART_HEIGHT = 120
STOCK_SHOWN = 8
STOCK_SCALE_WEEKS = 4
_MONTHS = {
    ENGLISH: "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
    SPANISH: "ene feb mar abr may jun jul ago sep oct nov dic".split(),
}
_DAYS = {
    ENGLISH: "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
    SPANISH: "lunes martes miércoles jueves viernes sábado domingo".split(),
}
_TABLE = "role='presentation' cellpadding='0' cellspacing='0' border='0'"
_WORD = re.compile(r"\w+")
_COUNT_WARNING = re.compile(r"below zero|negative|not assessed|negativ|bajo cero|sin evaluar", re.I)
_STOCK_HEADING = re.compile(r"inventor|stock|existencias", re.I)


def _dollars(value: Decimal) -> str:
    whole = value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return f"-${-whole:,}" if whole < 0 else f"${whole:,}"


def _short(value: Decimal) -> str:
    if abs(value) >= 1_000_000:
        return f"${(value / 1_000_000).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}M"
    if abs(value) >= 1000:
        return f"${(value / 1000).quantize(Decimal('1'), rounding=ROUND_HALF_UP)}K"
    return _dollars(value)


def _change(pct: str | None) -> tuple[str, str]:
    """Arrow and sign as well as color, so it also reads without color."""
    if pct is None:
        return "–", MUTED
    value = Decimal(pct)
    if value == 0:
        return "0%", MUTED
    return f"{'▲' if value > 0 else '▼'} {abs(value)}%", GOOD if value > 0 else BAD


def _inline(text: str) -> str:
    """Escape first: names come from QuickBooks and must never become HTML."""
    return re.sub(r"\*\*(.+?)\*\*", rf"<strong style='color:{INK}'>\1</strong>", escape(text))


def _card(title: str, body: str, note: str = "") -> str:
    small = f"<div style='font-size:13px;color:{MUTED};padding-top:2px'>{note}</div>" if note else ""
    return (
        f"<tr><td style='padding:0 0 12px'><table {_TABLE} width='100%' bgcolor='#ffffff' "
        f"style='background:#ffffff;border:1px solid {LINE};border-radius:12px'>"
        f"<tr><td style='padding:18px 16px'><div style='font-size:16px;font-weight:700;color:{INK}'>{title}</div>"
        f"{small}<div style='padding-top:14px'>{body}</div></td></tr></table></td></tr>"
    )


# ── the three headline numbers ────────────────────────────────────────────────

def _tile(label: str, value: str, note: str, color: str) -> str:
    return (
        f"<td width='33%' valign='top' style='padding:14px 6px 14px 12px'>"
        f"<div style='font-size:12px;color:{MUTED}'>{label}</div>"
        f"<div style='font-size:20px;font-weight:700;color:{INK};padding:4px 0 2px'>{value}</div>"
        f"<div style='font-size:12px;font-weight:600;color:{color}'>{note}</div></td>"
    )


def _tiles(figures: dict, alerts: list[dict] | None, lang: str) -> str:
    tiles = []
    if figures.get("sales"):
        row = figures["sales"]["last_30"]
        change, color = _change(row["change_pct"])
        note = t("briefing.email.vs_last_year", lang, change=change) if row["change_pct"] is not None \
            else t("briefing.email.no_last_year", lang)
        tiles.append(_tile(t("briefing.email.sales_30", lang), _dollars(row["sales"]), note, color))
    if figures.get("overdue"):
        row = figures["overdue"]
        tiles.append(_tile(t("briefing.email.overdue", lang), _dollars(row["amount"]),
                           t("briefing.email.invoices", lang, count=row["invoices"]),
                           BAD if row["invoices"] else GOOD))
    if alerts is not None:
        urgent = sum(1 for a in alerts if a.get("stock_status") in ("critical", "out_of_stock"))
        tiles.append(_tile(t("briefing.email.low_stock", lang), str(len(alerts)),
                           t("briefing.email.urgent", lang, count=urgent), BAD if urgent else MUTED))
    if not tiles:
        return ""
    return (
        f"<tr><td style='padding:0 0 12px'><table {_TABLE} width='100%' bgcolor='#ffffff' "
        f"style='background:#ffffff;border:1px solid {LINE};border-radius:12px'><tr>{''.join(tiles)}</tr></table></td></tr>"
    )


# ── sales this year against last year ─────────────────────────────────────────

def _column(value: Decimal, top: Decimal, color: str, label: str = "") -> str:
    height = int(max(value, Decimal("0")) / top * CHART_HEIGHT)
    bar = (f"<table {_TABLE} width='100%'><tr><td height='{height}' bgcolor='{color}' "
           f"style='height:{height}px;background:{color};border-radius:4px 4px 0 0;font-size:0;line-height:0'>"
           f"&nbsp;</td></tr></table>") if height else ""
    text = f"<div style='font-size:10px;color:{INK};text-align:center;padding-bottom:3px;white-space:nowrap'>{label}</div>" if label else ""
    return f"<td valign='bottom' style='vertical-align:bottom'>{text}{bar}</td>"


def _sales_chart(months: list[dict], lang: str) -> str:
    top = max([m["sales"] for m in months] + [m["last_year"] for m in months])
    if top <= 0:
        return ""
    bars, labels = [], []
    for month in months:
        change, color = _change(month["change_pct"])
        bars.append(
            f"<td width='{100 // len(months)}%' valign='bottom' style='padding:0 4px;vertical-align:bottom;"
            f"border-bottom:1px solid #d0d5dd'><table {_TABLE} width='100%' style='table-layout:fixed'><tr>"
            f"{_column(month['last_year'], top, GRAY)}<td width='2' style='font-size:0'>&nbsp;</td>"
            f"{_column(month['sales'], top, BLUE, _short(month['sales']))}</tr></table></td>")
        labels.append(
            f"<td align='center' style='padding:6px 0 0;font-size:12px;color:{MUTED}'>"
            f"{_MONTHS[lang][month['start'].month - 1]}"
            f"<div style='font-size:11px;font-weight:600;color:{color};white-space:nowrap'>{change}</div></td>")
    key = "".join(
        f"<span style='display:inline-block;width:10px;height:10px;border-radius:2px;background:{color}'></span>"
        f"<span style='font-size:12px;color:{MUTED}'>&nbsp;{name}&nbsp;&nbsp;&nbsp;</span>"
        for color, name in ((BLUE, t("briefing.email.this_year", lang)), (GRAY, t("briefing.email.last_year", lang))))
    return _card(
        t("briefing.email.sales_chart", lang),
        f"<div style='padding-bottom:12px'>{key}</div><table {_TABLE} width='100%' style='table-layout:fixed'>"
        f"<tr>{''.join(bars)}</tr><tr>{''.join(labels)}</tr></table>",
        t("briefing.email.sales_chart_note", lang))


# ── stock and overdue ─────────────────────────────────────────────────────────

def _stock(alerts: list[dict], lang: str) -> str:
    def weeks(alert: dict):
        if alert.get("stock_status") == "out_of_stock":
            return 0
        return alert["weeks_remaining"] if alert.get("weeks_remaining") is not None else 999

    rows = []
    for alert in sorted(alerts, key=lambda a: (weeks(a), str(a.get("product_name"))))[:STOCK_SHOWN]:
        left = weeks(alert)
        urgent = alert.get("stock_status") in ("critical", "out_of_stock")
        color = BAD if urgent else WARN
        if left == 999:
            label, share = t("briefing.email.stock_low", lang), None
        elif alert.get("stock_status") == "out_of_stock":
            label, share = t("briefing.email.stock_out", lang), 0
        else:
            label = t("briefing.email.weeks", lang, weeks=f"{left:.1f}")
            share = min(100, max(2, int(left / STOCK_SCALE_WEEKS * 100)))
        bar = ""
        if share is not None:
            filled = f"<td width='{share}%' height='8' bgcolor='{color}' style='background:{color};border-radius:4px;font-size:0;line-height:0'>&nbsp;</td>" if share else ""
            rest = "<td height='8' style='font-size:0;line-height:0'>&nbsp;</td>" if share < 100 else ""
            bar = (f"<table {_TABLE} width='100%' bgcolor='{LINE}' style='background:{LINE};border-radius:4px;"
                   f"margin-top:6px'><tr>{filled}{rest}</tr></table>")
        rows.append(
            f"<table {_TABLE} width='100%' style='margin-bottom:14px'><tr>"
            f"<td style='font-size:14px;color:{INK}'>{escape(str(alert.get('product_name') or ''))}</td>"
            f"<td align='right' style='font-size:13px;font-weight:700;color:{color};white-space:nowrap;padding-left:8px'>"
            f"{'&#9888;&#65038; ' if urgent else ''}{label}</td></tr>"
            f"<tr><td colspan='2'>{bar}</td></tr></table>")
    hidden = len(alerts) - len(rows)
    if hidden > 0:
        rows.append(f"<div style='font-size:13px;color:{MUTED}'>{t('briefing.email.more', lang, count=hidden)}</div>")
    return _card(t("briefing.email.stock", lang), "".join(rows),
                 t("briefing.email.stock_note", lang, weeks=STOCK_SCALE_WEEKS))


def _overdue(overdue: dict, lang: str) -> str:
    rows = "".join(
        f"<tr><td style='padding:9px 0;border-top:1px solid {LINE};font-size:14px;color:{INK}'>{escape(row['name'])}"
        f"<div style='font-size:12px;color:{MUTED}'>{t('briefing.email.days_late', lang, days=row['days'])}</div></td>"
        f"<td align='right' valign='top' style='padding:9px 0;border-top:1px solid {LINE};font-size:14px;"
        f"font-weight:700;color:{INK}'>{_dollars(row['amount'])}</td></tr>" for row in overdue["top"])
    return _card(t("briefing.email.call_first", lang), f"<table {_TABLE} width='100%'>{rows}</table>",
                 t("briefing.email.call_first_note", lang, shown=len(overdue["top"]), total=overdue["customers"]))


# ── Lola's own words ──────────────────────────────────────────────────────────

def _heading(line: str) -> str | None:
    if line.startswith("#"):
        return line.lstrip("#").strip()
    bold = re.fullmatch(r"\*\*([^*]+?):?\*\*:?", line)
    return bold.group(1) if bold else None


def _notes(text: str, charted: list[str]) -> str:
    """Lola's text. Under a stock heading, lines about products in the chart are
    left out. Everything else there stays, such as a count that needs checking."""
    # Lola shortens names ("Malta Real" for "Malta Real 24x12oz"): two words identify one.
    names = [" ".join(_WORD.findall(name.casefold())[:2]) for name in charted]
    parts, stock_heading = [], None
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or re.fullmatch(r"[-*_]{3,}", line):
            continue
        heading = _heading(line)
        if heading is not None:
            title = f"<div style='font-size:14px;font-weight:700;color:{INK};padding:12px 0 4px'>{_inline(heading)}</div>"
            stock_heading = None
            if names and _STOCK_HEADING.search(heading):
                stock_heading = title  # shown only if a line below it stays
            elif not line.startswith("# "):  # the page header is already the title
                parts.append(title)
            continue
        if stock_heading is not None:
            words = f" {' '.join(_WORD.findall(line.casefold()))} "
            if any(name and f" {name} " in words for name in names) and not _COUNT_WARNING.search(line):
                continue
            parts.append(stock_heading)
            stock_heading = ""
        item = re.match(r"(?:([-*•])|(\d+)[.)])\s+(.*)", line)
        if item:
            mark = item.group(2) or "•"
            parts.append(
                f"<table {_TABLE} width='100%'><tr><td width='24' valign='top' style='padding:5px 0;font-size:14px;"
                f"font-weight:700;color:{BLUE}'>{mark}</td><td style='padding:5px 0;font-size:14px;line-height:21px;"
                f"color:{MUTED}'>{_inline(item.group(3))}</td></tr></table>")
        else:
            parts.append(f"<div style='padding:5px 0;font-size:14px;line-height:21px;color:{MUTED}'>{_inline(line)}</div>")
    return "".join(parts)


def briefing_html(text: str, language: str = ENGLISH, *, company_name: str = "", figures: dict | None = None,
                  inventory_alerts: list[dict] | None = None, app_url: str = "") -> str:
    lang = normalize_language(language) or ENGLISH
    figures = figures or {}
    today = figures.get("today")
    when = ""
    if today:
        day, month = _DAYS[lang][today.weekday()], _MONTHS[lang][today.month - 1]
        when = f"{day}, {today.day} {month} {today.year}" if lang == SPANISH else f"{day}, {month} {today.day}, {today.year}"
    all_stock_shown = bool(inventory_alerts) and len(inventory_alerts) <= STOCK_SHOWN
    notes = _notes(text, [str(a.get("product_name") or "") for a in inventory_alerts] if all_stock_shown else [])
    sections = [_tiles(figures, inventory_alerts, lang)]
    if notes:
        sections.append(_card(t("briefing.email.notes", lang), notes))
    if figures.get("sales"):
        sections.append(_sales_chart(figures["sales"]["months"], lang))
    if figures.get("overdue") and figures["overdue"]["top"]:
        sections.append(_overdue(figures["overdue"], lang))
    if inventory_alerts:
        sections.append(_stock(inventory_alerts, lang))
    if app_url.startswith("https://"):
        sections.append(
            f"<tr><td align='center' style='padding:8px 0 16px'><a href='{escape(app_url, quote=True)}' "
            f"style='display:inline-block;background:{BLUE};color:#ffffff;font-size:15px;font-weight:700;"
            f"text-decoration:none;padding:13px 28px;border-radius:8px'>{t('briefing.email.open', lang)}</a></td></tr>")
    return (
        f"<!doctype html><html lang='{'es' if lang == SPANISH else 'en'}'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'></head>"
        f"<body style='margin:0;padding:0;background:{CANVAS}'>"
        f"<table {_TABLE} width='100%' bgcolor='{CANVAS}' style='background:{CANVAS};{FONT}'>"
        f"<tr><td align='center' style='padding:12px 8px'><table {_TABLE} width='100%' style='max-width:600px;{FONT}'>"
        f"<tr><td style='padding:0 0 12px'><table {_TABLE} width='100%' bgcolor='{NAVY}' "
        f"style='background:{NAVY};border-radius:12px'><tr><td style='padding:22px 18px'>"
        f"<div style='font-size:13px;color:#c7d2fe'>{when}</div>"
        f"<div style='font-size:22px;font-weight:700;color:#ffffff;padding-top:4px'>{t('briefing.email.hello', lang)}</div>"
        f"<div style='font-size:14px;color:#c7d2fe;padding-top:2px'>{escape(company_name)}</div>"
        f"</td></tr></table></td></tr>{''.join(sections)}"
        f"<tr><td align='center' style='padding:4px 0 16px;font-size:12px;color:{MUTED}'>"
        f"{t('briefing.email.footer', lang)}</td></tr></table></td></tr></table></body></html>"
    )
