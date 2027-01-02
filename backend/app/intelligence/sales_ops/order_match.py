"""Match what a customer or rep wrote to the real customer, product and price.

Reps write in shorthand: "abc liquors in ozone park 2 la fuerza 1.5, 2 la
fuerza 375 and 5 la fuerza regular". This module finds the customer by name and
place, finds each product in the QuickBooks catalog, and works out a size that
was left out. It never hides a guess:

* ``matched``  the words lead to exactly one product
* ``assumed``  something was filled in (a missing size, a misspelling); the
               reason is kept and a person confirms it
* ``unclear``  more than one product fits, or none; a person picks

Pure functions: nothing here reads a database, QuickBooks or an AI model.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
from typing import Any, Iterable, Mapping, Optional, Sequence

from .common import CENT, clean, dec, money, qty_str
from .order_check import resolve_price

MATCHED, ASSUMED, UNCLEAR = "matched", "assumed", "unclear"
USUAL_SIZE = "750ml"
MAX_CANDIDATES = 6

_STOP = frozenset("a an and the of for please send me need order de y el los las del con para por cs case cases "
                  "caja cajas btl btls bottle bottles botella botellas can cans lata latas x qty each ea units unit".split())
# Words people use for the same thing; the first is the one compared.
_SAME = [("blanco", "bianco", "blanca", "white", "silver", "plata", "plato"), ("tinto", "rojo", "rosso", "red"),
         ("gold", "oro", "dorado"), ("rose", "rosado", "rosa"), ("anejo", "aged"), ("cabernet", "cab"),
         ("whiskey", "whisky"), ("year", "yr", "yrs", "years", "anos", "ano"), ("rum", "ron"), ("beer", "cerveza"),
         ("bodega", "deli", "grocery"), ("liquors", "liquor", "licores"), ("wines", "wine", "vinos"),
         ("street", "st"), ("avenue", "ave", "av"), ("boulevard", "blvd"), ("road", "rd")]
_CANON = {word: group[0] for group in _SAME for word in group}
_CONTAINERS = {"can": "can", "cans": "can", "lata": "can", "latas": "can", "bottle": "bottle", "bottles": "bottle", "botella": "bottle",
               "botellas": "bottle"}

_UNIT = r"(ml|cl|lt?|ltrs?|liters?|litres?|litros?|oz|lbs?|ct|kg|g)"
_SIZE = re.compile(rf"(?:(?P<pack>\d{{1,3}})\s*[x/]\s*)?(?P<n>\d{{1,4}}(?:\.\d{{1,2}})?)\s*(?P<unit>{_UNIT[1:-1]})\b", re.I)
_PACK_BARE = re.compile(r"\b(?P<pack>\d{1,3})\s*[x/]\s*(?P<n>50|187|200|375|500|700|750|1000|1\.5|1\.75)\b", re.I)
_BARE = re.compile(r"(?<![\w.$])(50|187|200|375|500|700|750|1000|1\.0|1\.5|1\.75|3\.0)(?:'?s)?(?![\w.%]|\.\d)", re.I)
_WORD_SIZES = {"magnum": "1500ml", "magnums": "1500ml", "handle": "1750ml", "handles": "1750ml", "half": "375ml",
               "halves": "375ml", "pint": "375ml", "pints": "375ml", "nip": "50ml", "nips": "50ml", "mini": "50ml",
               "minis": "50ml", "liter": "1000ml", "liters": "1000ml", "litro": "1000ml", "litros": "1000ml",
               "litre": "1000ml", "fifth": USUAL_SIZE, "fifths": USUAL_SIZE}
_REGULAR = frozenset(("regular", "regulars", "reg", "normal", "standard", "std"))

# New York neighbourhoods reps name, with their ZIP codes: QuickBooks usually
# holds only "New York", "Brooklyn" or "Queens". Used as a clue, always shown.
NEIGHBORHOODS: dict[str, tuple[str, ...]] = {
    "ozone park": ("11416", "11417"), "south ozone park": ("11420", "11436"), "howard beach": ("11414",),
    "woodhaven": ("11421",), "richmond hill": ("11418", "11419"), "jamaica": ("11432", "11433", "11434", "11435"),
    "astoria": ("11102", "11103", "11105", "11106"), "long island city": ("11101", "11109"), "sunnyside": ("11104",),
    "woodside": ("11377",), "jackson heights": ("11372",), "elmhurst": ("11373",), "corona": ("11368",),
    "flushing": ("11354", "11355", "11358"), "bayside": ("11360", "11361", "11364"), "ridgewood": ("11385",),
    "forest hills": ("11375",), "rego park": ("11374",), "far rockaway": ("11691",), "queens village": ("11427", "11428", "11429"),
    "washington heights": ("10032", "10033", "10040"), "inwood": ("10034",), "dyckman": ("10034", "10040"),
    "harlem": ("10026", "10027", "10030", "10037", "10039"), "east harlem": ("10029", "10035"),
    "upper east side": ("10021", "10028", "10065", "10075", "10128"), "upper west side": ("10023", "10024", "10025"),
    "lower east side": ("10002",), "east village": ("10003", "10009"), "chinatown": ("10002", "10013"),
    "soho": ("10012", "10013"), "chelsea": ("10001", "10011"), "midtown": ("10018", "10019", "10022", "10036", "10017"),
    "bushwick": ("11206", "11207", "11221", "11237"), "williamsburg": ("11206", "11211", "11249"),
    "greenpoint": ("11222",), "bed stuy": ("11205", "11206", "11216", "11221", "11233"),
    "crown heights": ("11213", "11216", "11225", "11238"), "flatbush": ("11226",), "east new york": ("11207", "11208", "11239"),
    "cypress hills": ("11208",), "brownsville": ("11212",), "canarsie": ("11236",), "sunset park": ("11220", "11232"),
    "bay ridge": ("11209", "11220"), "bensonhurst": ("11204", "11214"), "park slope": ("11215", "11217"),
    "coney island": ("11224",), "sheepshead bay": ("11235",), "red hook": ("11231",),
    "mott haven": ("10451", "10454", "10455"), "fordham": ("10458", "10468"), "hunts point": ("10474", "10459"),
    "riverdale": ("10463", "10471"), "parkchester": ("10462",), "soundview": ("10472", "10473"),
    "kingsbridge": ("10463", "10468"), "morris park": ("10461", "10462"), "tremont": ("10453", "10457"),
}
_BOROUGH_ZIPS = {"manhattan": ("100", "101", "102"), "bronx": ("104",), "brooklyn": ("112",), "staten island": ("103",),
                 "queens": ("110", "111", "113", "114", "116")}


# ── words and sizes ──────────────────────────────────────────────────────────

def fold(text: Any) -> str:
    raw = unicodedata.normalize("NFKD", clean(text, 400)).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9.]+", " ", raw.replace("'", "")).split())


def code(text: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", clean(text, 120).upper())


def _ml(number: str, unit: str) -> str:
    n, u = Decimal(number), unit.lower()
    if u.startswith("l") and not u.startswith("lb"):
        n, u = n * 1000, "ml"
    elif u == "cl":
        n, u = n * 10, "ml"
    elif u == "lbs":
        u = "lb"
    return f"{format(n.normalize(), 'f')}{u}"


def _bare_size(number: str) -> str:
    n = Decimal(number)
    return _ml(number, "l") if n < 10 else _ml(number, "ml")


def show_size(size: str) -> str:
    if size.endswith("ml") and Decimal(size[:-2]) >= 1000:
        return f"{format((Decimal(size[:-2]) / 1000).normalize(), 'f')}L"
    return size


def split_size(text: Any) -> tuple[str, Optional[str], bool]:
    """(words without the size, the size, whether "regular" was written)."""
    words = " " + unicodedata.normalize("NFKD", clean(text, 400)).encode("ascii", "ignore").decode().lower() + " "
    size = None
    for pattern in (_SIZE, _PACK_BARE, _BARE):
        found = pattern.search(words)
        if found:
            groups = found.groupdict()
            size = _ml(groups["n"], groups["unit"]) if groups.get("unit") else _bare_size(groups.get("n") or found.group(1))
            words = words[:found.start()] + " " + words[found.end():]
            break
    kept, regular = [], False
    each = fold(words).split()
    for n, word in enumerate(each):
        if size is None and word in _WORD_SIZES and each[n + 1:n + 2] != ["barrel"]:
            size = _WORD_SIZES[word]
        elif word in _REGULAR:
            regular = True
        else:
            kept.append(word)
    return " ".join(kept), size, regular


def _tokens(text: str) -> list[str]:
    out = []
    for word in fold(text).replace(".", " ").split():
        word = _CANON.get(word, word)
        if word not in _STOP:
            out.append(word)
    return out


def _same_word(a: str, b: str) -> float:
    if a == b:
        return 1.0
    if a.isdigit() or b.isdigit():
        return 0.0
    if a.rstrip("s") == b.rstrip("s"):
        return 1.0
    short, long = sorted((a, b), key=len)
    if len(short) >= 3 and long.startswith(short):
        return 0.9
    if len(short) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.8:
        return 0.85
    return 0.0


class Catalog:
    """The company's sellable products, prepared for matching."""

    def __init__(self, items: Iterable[Mapping[str, Any]]):
        self.items: list[dict] = []
        for raw in items:
            if raw.get("active") is False or not raw.get("id") or not raw.get("name"):
                continue
            words, size, _ = split_size(raw["name"])
            tokens = _tokens(words)
            containers = {_CONTAINERS[t] for t in fold(words).split() if t in _CONTAINERS}
            self.items.append({**raw, "id": str(raw["id"]), "sku": str(raw.get("sku") or ""), "size": size,
                               "tokens": tokens, "containers": containers,
                               "family": " ".join(tokens)})
        self.by_id = {i["id"]: i for i in self.items}
        counts = Counter(t for i in self.items for t in set(i["tokens"]))
        total = max(1, len(self.items))
        self.weight = {t: 1 + math.log(total / n) for t, n in counts.items()}
        self.unknown_weight = 1 + math.log(total)

    def sizes(self, family: str) -> int:
        return len({i["size"] for i in self.items if i["family"] == family})

    def score(self, asked: Sequence[str], item: Mapping[str, Any]) -> tuple[float, float]:
        """(share of the asked words found, share of the product's words asked for)."""
        got = want = back = 0.0
        used: set[str] = set()
        for token in asked:
            best, word = max(((_same_word(token, t), t) for t in item["tokens"]), default=(0.0, ""))
            weight = self.weight.get(word if best else token, self.unknown_weight)
            want += weight
            got += weight * best
            if best:
                used.add(word)
        mine = sum(self.weight[t] for t in set(item["tokens"]))
        back = sum(self.weight[t] for t in used)
        return (got / want if want else 0.0), (back / mine if mine else 0.0)


def _option(item: Mapping[str, Any]) -> dict:
    return {"item_id": item["id"], "name": item["name"], "sku": item["sku"], "price": money(dec(item.get("price")))}


# ── reading a short message ──────────────────────────────────────────────────

_QTY = re.compile(r"(?<![\w.$#/-])(\d{1,4}) ?(cs|cases?|cajas?|btls?|bottles?|botellas?|x)? (?=[a-z])", re.I)
_NOT_QTY_AFTER = frozenset("and y ml cl l lt liter liters litre litro litros oz lb lbs ct year years yr yrs ano anos pack pk "
                           "percent proof st nd rd th street avenue ave blvd road de".split())
_KNOWN_SIZES = frozenset(("50", "187", "200", "375", "500", "700", "750", "1000"))
_PLACE = re.compile(r" (?:in|at|on|from|en|@) | ?[,;] ?| - ", re.I)


def _without_ending(text: str) -> str:
    """Drop the commas and "and" left between two products."""
    while True:
        text = text.rstrip(" ,;.&")
        start, _, last = text.rpartition(" ")
        if last.lower() not in ("and", "y", "plus"):
            return text.strip(" ,;")
        text = start


def parse_short_order(text: Any) -> dict:
    """Split "customer in place 2 product size 5 product" without any AI.

    A number starts a new line only when a product word follows it and it is
    not itself a bottle size, a year or part of the previous product.
    """
    flat = clean(text, 4000)
    starts = []
    for m in _QTY.finditer(flat):
        number, after = m.group(1), fold(flat[m.end():m.end() + 20]).split()
        if int(number) == 0 or not after or 1900 <= int(number) <= 2099:
            continue
        if not m.group(2) and after[0] in _NOT_QTY_AFTER:
            continue
        # "la fuerza 375 and" / "la fuerza 750 5 brugal": a size, not a count.
        if not m.group(2) and number in _KNOWN_SIZES and starts:
            continue
        starts.append(m)
    head = flat[:starts[0].start()] if starts else flat
    lines = []
    for i, m in enumerate(starts):
        body = flat[m.end():starts[i + 1].start() if i + 1 < len(starts) else len(flat)]
        price = re.search(r"(?:@ ?|at )?\$ ?(\d{1,6}(?:\.\d{1,2})?)", body)
        if price:
            body = body[:price.start()] + " " + body[price.end():]
        body = _without_ending(clean(body, 400))
        unit = (m.group(2) or "").lower()
        lines.append({"qty": m.group(1), "text": re.sub(r"^of ", "", body, flags=re.I), "sku": "",
                      "unit": "bottle" if unit.startswith("b") else "case" if unit.startswith("c") else "",
                      "unit_price": price.group(1) if price else None})
    head = re.sub(r"^(?:hi|hello|hola|hey)\b[ ,]{0,3}", "", head.strip(" ,;:-"), flags=re.I)
    head = re.sub(r"^(?:order|pedido|new order)\b ?(?:for|from|para|de)?\b ?[:\-]? ?", "", head, flags=re.I)
    parts = [p for p in _PLACE.split(head, maxsplit=1) if p.strip()]
    return {"customer": parts[0].strip(" ,;:") if parts else "",
            "place": parts[1].strip(" ,;:") if len(parts) > 1 else "", "lines": [line for line in lines if line["text"]]}


# ── customer ─────────────────────────────────────────────────────────────────

def address_text(customer: Mapping[str, Any]) -> str:
    parts = [clean(customer.get(k), 120) for k in ("street", "city", "state", "zip")]
    return ", ".join(p for p in parts if p)


def _in_place(customer: Mapping[str, Any], place: str) -> bool:
    wanted = fold(place)
    if not wanted:
        return False
    zip5 = clean(customer.get("zip"), 10)[:5]
    for area, zips in NEIGHBORHOODS.items():
        if re.search(rf"\b{area}\b", wanted) and zip5 in zips and not (area == "ozone park" and "south ozone" in wanted):
            return True
    for borough, prefixes in _BOROUGH_ZIPS.items():
        if borough in wanted and zip5[:3] in prefixes:
            return True
    where = set(_tokens(address_text(customer)))
    asked = [t for t in _tokens(place) if t not in ("street", "avenue", "boulevard", "road", "park")]
    return bool(asked) and all(any(_same_word(t, w) >= 0.85 for w in where) for t in asked)


def _split_place(name: str, customers: Sequence[Mapping[str, Any]]) -> tuple[str, str]:
    """"hudson vine hoboken" -> ("hudson vine", "hoboken"): a place written without "in"."""
    words = fold(name)
    known = {*NEIGHBORHOODS, *_BOROUGH_ZIPS, *(fold(c.get("city")) for c in customers)} - {""}
    ending = max((k for k in known if words.endswith(" " + k)), key=len, default="")
    return (words[:-len(ending)].strip(), ending) if ending else (words, "")


def match_customer(name: Any, place: Any, email: Any, customers: Sequence[Mapping[str, Any]]) -> dict:
    """The QuickBooks customer an order is for, with the address to confirm."""
    first = _match_customer(name, place, email, customers)
    if first["status"] != MATCHED and not clean(place, 200):
        short, ending = _split_place(clean(name, 200), customers)
        if ending:
            second = _match_customer(short, ending, email, customers)
            if second["status"] == MATCHED or first["status"] == UNCLEAR:
                return {**second, "asked": first["asked"]}
    return first


def _match_customer(name: Any, place: Any, email: Any, customers: Sequence[Mapping[str, Any]]) -> dict:
    def answer(status: str, found: Optional[Mapping[str, Any]], note: str, options: Iterable[Mapping[str, Any]] = ()) -> dict:
        return {"status": status, "customer_id": str(found["id"]) if found else "", "name": found["name"] if found else "",
                "address": address_text(found) if found else "", "state": clean(found.get("state"), 2).upper() if found else "",
                "phone": clean(found.get("phone"), 40) if found else "", "email": clean(found.get("email"), 320) if found else "",
                "asked": clean(" ".join(x for x in (clean(name, 120), clean(place, 120)) if x), 240), "note": note,
                "candidates": [{"customer_id": str(c["id"]), "name": c["name"], "address": address_text(c)}
                               for c in list(options)[:MAX_CANDIDATES]]}

    words, place_words = _tokens(clean(name, 200)), clean(place, 200)
    sender = clean(email, 320).lower()
    by_email = [c for c in customers if sender and clean(c.get("email"), 320).lower() == sender]
    if not words:
        if len(by_email) == 1:
            return answer(MATCHED, by_email[0], "Found by the sender's email address")
        return answer(UNCLEAR, None, "The order does not say which customer it is for", by_email)
    counts = Counter(t for c in customers for t in set(_tokens(c["name"])))
    total = max(1, len(customers))
    weight = lambda t: 1 + math.log(total / counts[t]) if counts.get(t) else 1 + math.log(total)  # noqa: E731
    scored = []
    for c in customers:
        theirs = _tokens(c["name"])
        got = want = back = 0.0
        for t in words:
            best, word = max(((_same_word(t, w), w) for w in theirs), default=(0.0, ""))
            w = weight(word if best else t)
            want, got = want + w, got + w * best
            back += w if best else 0
        size = sum(weight(t) for t in set(theirs)) or 1
        scored.append((got / want if want else 0, min(1.0, back / size), c))
    # Most of the words must be there; a single shared "Liquors" is not a match.
    scored = [s for s in scored if s[0] >= 0.6]
    scored.sort(key=lambda s: (-round(s[0], 3), -round(s[1], 3), s[2]["name"]))
    if not scored:
        if len(by_email) == 1:
            return answer(ASSUMED, by_email[0], "Found by the sender's email address; the name on the order is different", by_email)
        return answer(UNCLEAR, None, "No customer in QuickBooks has that name")
    options = [s[2] for s in scored]
    exact = [c for c in options if fold(c["name"]) == fold(name)]
    top = exact or [s[2] for s in scored if s[0] >= scored[0][0] - 0.03 and s[1] >= scored[0][1] - 0.25]
    if len(by_email) == 1 and by_email[0] in options:
        return answer(MATCHED, by_email[0], "Name and sender's email address agree", options)
    here = [c for c in top if _in_place(c, place_words)] or [c for c in options if _in_place(c, place_words)]
    if place_words and len(here) == 1:
        good = here[0] in top and scored[0][0] >= 0.9
        return answer(MATCHED if good else ASSUMED, here[0],
                      "Name and place agree" if good else "Closest name in that place", options)
    if len(top) > 1:
        return answer(UNCLEAR, None, "More than one customer has a name like that", here or top)
    only, sure = top[0], scored[0][0] >= 0.9
    if place_words and not here:
        return answer(ASSUMED, only, f"The address in QuickBooks does not mention {clean(place_words, 60)}", options)
    return answer(MATCHED if sure else ASSUMED, only, "" if sure else "The name is spelled differently", options)


# ── products ─────────────────────────────────────────────────────────────────

def _variants(line: Mapping[str, Any], catalog: Catalog) -> dict:
    """Products whose words fit a line, before the size is considered."""
    text = f"{line.get('text') or ''}"
    words, size, regular = split_size(text)
    asked = [t for t in _tokens(words)]
    box = {_CONTAINERS[t] for t in fold(words).split() if t in _CONTAINERS}
    if not asked:
        return {"fits": [], "near": [], "size": size, "regular": regular, "cover": 0.0}
    scored = [(*catalog.score(asked, item), item) for item in catalog.items]
    scored = [s for s in scored if s[0] >= 0.45]
    scored.sort(key=lambda s: (-round(s[0], 3), -round(s[1], 3), s[2]["name"]))
    if not scored:
        return {"fits": [], "near": [], "size": size, "regular": regular, "cover": 0.0}
    best = scored[0][0]
    fits = [s for s in scored if s[0] >= best - 0.02]
    # "Santo Faro Rum Blanco" names one product even though it also fits a longer name.
    fullest = max(s[1] for s in fits)
    if fullest >= 0.99:
        fits = [s for s in fits if s[1] >= 0.99]
    if box:
        same_box = [s for s in fits if s[2]["containers"] & box]
        fits = same_box or fits
    return {"fits": [s[2] for s in fits], "near": [s[2] for s in scored[:MAX_CANDIDATES]],
            "size": size, "regular": regular, "cover": best}


def _by_code(line: Mapping[str, Any], catalog: Catalog) -> Optional[dict]:
    wanted = {code(line.get("sku")), code(line.get("text"))}
    wanted |= {code(w) for w in clean(line.get("text"), 200).split() if any(ch.isdigit() for ch in w) or "-" in w}
    wanted -= {""}
    hits = [i for i in catalog.items if len(code(i["sku"])) >= 3 and code(i["sku"]) in wanted]
    return hits[0] if len(hits) == 1 else None


def match_products(lines: Sequence[Mapping[str, Any]], catalog: Catalog,
                   remembered: Mapping[str, str] | None = None) -> list[dict]:
    """One result per line, in order. ``remembered``: wording a person confirmed before -> product id."""
    remembered = remembered or {}
    results: list[Optional[dict]] = [None] * len(lines)

    def done(i: int, status: str, item: Optional[Mapping[str, Any]], note: str, options: Iterable[Mapping[str, Any]] = ()) -> None:
        seen, unique = set(), []
        for o in options:
            if o["id"] not in seen:
                seen.add(o["id"]); unique.append(_option(o))
        results[i] = {"status": status, "item": item, "note": note, "candidates": unique[:MAX_CANDIDATES]}

    pending: list[tuple[int, dict]] = []
    for i, line in enumerate(lines):
        known = catalog.by_id.get(remembered.get(fold(line.get("text")), ""))
        if known:
            done(i, MATCHED, known, "Same wording as an earlier order")
            continue
        found = _variants(line, catalog)
        item = _by_code(line, catalog)
        if item:
            agrees = not _tokens(split_size(line.get("text"))[0]) or code(line.get("text")) == code(item["sku"]) \
                or item in found["near"] or found["cover"] < 0.45
            done(i, MATCHED if agrees else ASSUMED, item, "" if agrees else "The item number and the name do not agree", found["near"])
            continue
        if not found["fits"] or found["cover"] < 0.6:
            done(i, UNCLEAR, None, "No product in the catalog fits these words", found["near"])
            continue
        spelled = found["cover"] >= 0.97
        fits, size = found["fits"], found["size"]
        if size is None:
            pending.append((i, found))
            continue
        right = [f for f in fits if f["size"] == size]
        if len(right) == 1:
            done(i, MATCHED if spelled else ASSUMED, right[0], "" if spelled else "The name is spelled differently", [*right, *fits])
        elif right:
            done(i, UNCLEAR, None, "More than one product fits; pick the right one", right)
        else:
            done(i, UNCLEAR, None, f"We do not have this product in {show_size(size)}", fits)

    # Sizes left out: look at what the same order already asked for.
    for i, found in pending:
        fits, spelled = found["fits"], found["cover"] >= 0.97
        if len(fits) == 1:
            done(i, MATCHED if spelled else ASSUMED, fits[0], "" if spelled else "The name is spelled differently", fits)
            continue
        if len({f["family"] for f in fits}) > 1 or len({f["size"] for f in fits}) != len(fits):
            done(i, UNCLEAR, None, "More than one product fits; pick the right one", fits)
            continue
        family = fits[0]["family"]
        taken = {r["item"]["size"] for r in results if r and r["item"] and r["item"]["family"] == family}
        left = [f for f in fits if f["size"] not in taken]
        usual = next((f for f in fits if f["size"] == USUAL_SIZE), None)
        if usual and found["regular"]:
            done(i, ASSUMED, usual, f"\"Regular\" read as {USUAL_SIZE}", fits)
        elif taken and len(left) == 1:
            done(i, ASSUMED, left[0], f"No size given: {show_size(left[0]['size'] or '')} is the only size not already on this order", fits)
        elif usual and usual in left:
            done(i, ASSUMED, usual, f"No size given: {USUAL_SIZE} is the usual size", fits)
        else:
            done(i, UNCLEAR, None, "No size given; pick the size", left or fits)
    return [r for r in results if r is not None]


# ── price and the whole order ────────────────────────────────────────────────

def our_price(item: Mapping[str, Any], customer_id: str, book: Sequence[Mapping[str, Any]], on: date) -> Optional[Decimal]:
    """This customer's approved price when there is one, else the QuickBooks price."""
    if customer_id and item["sku"]:
        entry, _ = resolve_price([b for b in book if clean(b.get("customer_ref"), 120) == customer_id], item["sku"], customer_id, on)
        special = dec((entry or {}).get("list_price_per_case"))
        if special is not None and special > 0:
            return special.quantize(CENT, ROUND_HALF_UP)
    price = dec(item.get("price"))
    return price.quantize(CENT, ROUND_HALF_UP) if price is not None and price > 0 else None


def build_match(*, asked: Mapping[str, Any], customers: Sequence[Mapping[str, Any]], catalog: Catalog,
                book: Sequence[Mapping[str, Any]] = (), remembered: Mapping[str, str] | None = None,
                choices: Mapping[str, Any] | None = None, on: date) -> dict:
    """Match a whole order. ``choices`` are a person's decisions and always win.

    ``asked``: {customer, place, email, customer_id?, lines: [{qty, text, sku, unit, unit_price}]}
    ``choices``: {customer_id?, lines: {"<index>": {item_id?, qty?, price?, ok?}}}
    """
    choices = choices or {}
    wanted = str(choices.get("customer_id") or asked.get("customer_id") or "")
    picked = next((c for c in customers if str(c["id"]) == wanted), None) if wanted else None
    if picked:
        customer = {**match_customer(picked["name"], "", "", [picked]), "status": MATCHED,
                    "note": "Picked by a person" if choices.get("customer_id") else "",
                    "asked": clean(f"{asked.get('customer') or ''} {asked.get('place') or ''}", 240)}
    else:
        customer = match_customer(asked.get("customer"), asked.get("place"), asked.get("email"), customers)
        if customer["status"] == ASSUMED and choices.get("customer_ok"):
            customer.update(status=MATCHED, note="Confirmed by a person")
    chosen = choices.get("lines") or {}
    source = list(asked.get("lines") or [])
    found = match_products(source, catalog, remembered)
    lines, problems, total = [], [], Decimal("0")
    if customer["status"] != MATCHED:
        problems.append(customer["note"] or "Check the customer")
    for i, (line, hit) in enumerate(zip(source, found)):
        choice = chosen.get(str(i)) or {}
        if choice.get("remove"):
            lines.append({"n": i, "asked": clean(line.get("text"), 200), "removed": True})
            continue
        item, status, note = hit["item"], hit["status"], hit["note"]
        if choice.get("item_id"):
            item = catalog.by_id.get(str(choice["item_id"]))
            status, note = (MATCHED, "Picked by a person") if item else (UNCLEAR, "That product is no longer in QuickBooks")
        elif choice.get("ok") and status == ASSUMED:
            status, note = MATCHED, f"Confirmed: {note}" if note else "Confirmed by a person"
        qty = dec(choice.get("qty") if choice.get("qty") not in (None, "") else line.get("qty"))
        issues = [] if status == MATCHED else [note]
        if qty is None or qty <= 0 or qty > 1_000_000:
            qty = None
            issues.append("Check the quantity")
        if line.get("unit") == "bottle" and not choice.get("unit_ok") and choice.get("qty") in (None, ""):
            issues.append("The order says bottles; enter the number of cases")
        theirs = dec(line.get("unit_price"))
        ours = our_price(item, customer["customer_id"], book, on) if item else None
        price = dec(choice.get("price")) if choice.get("price") not in (None, "") else None
        if price is not None and price < 0:
            price = None
        price_status = "ok"
        if price is None and item:
            if ours is None:
                price_status = "missing"
                issues.append("No price in QuickBooks; enter the price")
            elif theirs is not None and theirs.quantize(CENT, ROUND_HALF_UP) != ours:
                price_status = "differs"
                issues.append(f"The order says ${money(theirs)}; our price is ${money(ours)}. Pick one")
            else:
                price = ours
        amount = (qty * price).quantize(CENT, ROUND_HALF_UP) if qty is not None and price is not None else None
        total += amount or 0
        problems += [f"{clean(line.get('text'), 60) or 'Line ' + str(i + 1)}: {x}" for x in issues]
        lines.append({
            "n": i, "asked": clean(line.get("text"), 200), "asked_sku": clean(line.get("sku"), 120), "status": status, "note": note,
            "item_id": item["id"] if item else "", "item_name": item["name"] if item else "", "sku": item["sku"] if item else "",
            "qty": qty_str(qty), "unit": line.get("unit") or "", "their_price": money(theirs), "our_price": money(ours),
            "price": money(price), "price_status": price_status, "amount": money(amount), "issues": issues,
            "candidates": hit["candidates"],
            # A size worked out for this order must not be reused for the next one.
            "size_filled": bool(item) and split_size(line.get("text"))[1] is None and catalog.sizes(item["family"]) > 1})
    live = [line for line in lines if not line.get("removed")]
    if not live:
        problems.append("No products could be read; open the original message")
    return {"customer": customer, "lines": lines, "problems": problems, "ready": not problems, "total": money(total)}


def check_back_message(match: Mapping[str, Any], *, rep_name: str = "") -> dict:
    """The note that asks a rep "is this right?": customer, address and exact products."""
    customer = match["customer"]
    out = [f"Hi {clean(rep_name, 60)}," if rep_name else "Hi,", "", "Please check this order before it goes in:", ""]
    if customer["name"]:
        out += [f"Customer: {customer['name']}", f"Address: {customer['address'] or 'none on file in QuickBooks'}"]
        if customer["status"] != MATCHED and customer["note"]:
            out.append(f"  Please check: {customer['note']}.")
    else:
        out.append(f"Customer: not sure which one. You wrote \"{customer['asked']}\". {customer['note']}.")
        out += [f"  - {c['name']}, {c['address'] or 'no address on file'}" for c in customer["candidates"]]
    out += ["", "Products:"]
    for line in match["lines"]:
        if line.get("removed"):
            continue
        amount = line["qty"] or "?"
        if line["item_name"]:
            number = f" (item {line['sku']})" if line["sku"] else ""
            out.append(f"  {amount} x {line['item_name']}{number}")
        else:
            out.append(f"  {amount} x \"{line['asked']}\" - not sure which product")
            out += [f"      - {c['name']}" for c in line["candidates"]]
        if line["status"] == ASSUMED and line["note"]:
            out.append(f"      Please check: {line['note']}.")
    out += ["", "Reply YES if everything is right, or reply with what to change."]
    name = customer["name"] or customer["asked"] or "customer"
    return {"subject": f"Please confirm this order: {clean(name, 80)}", "body": "\n".join(out)}
