"""Where a QuickBooks Online sale was delivered."""
from __future__ import annotations

import re

_STATE_ZIP = re.compile(r"\b([A-Z]{2})[ ,]+(\d{5})(?:-\d{4})?\s*(?:US|USA|United States)?\s*$")


def delivered_to(raw: dict) -> tuple[str | None, str | None]:
    """(state, ZIP) the goods went to.

    The billing address stands in only when a sale has no shipping address. A
    shipping address that cannot be read stays unknown: guessing the billing
    state could report the sale to the wrong state.
    """
    for name in ("ShipAddr", "BillAddr"):
        address = raw.get(name)
        if not isinstance(address, dict):
            continue
        state, postal = address.get("CountrySubDivisionCode"), address.get("PostalCode")
        if state:
            return state, postal
        # QuickBooks often keeps the whole address as printed lines.
        printed = [str(address[f"Line{i}"]).strip() for i in range(1, 6) if address.get(f"Line{i}")]
        for line in reversed(printed):
            found = _STATE_ZIP.search(line)
            if found:
                return found[1], found[2]
        if printed or postal or address.get("City"):
            return None, postal
    return None, None
