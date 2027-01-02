"""Who gets credit for a sale. The one rule every screen uses.

1. The sales rep named on the QuickBooks invoice.
2. When the invoice names nobody, the rep the customer is assigned to.
3. Otherwise nobody.

So giving a customer to another rep never moves past sales that name a rep.
A name that matches exactly one team member is that person; two people with the
same name match nobody, because guessing could pay the wrong one.

Credit is not access. A name on an invoice never decides what somebody may see:
that is always the customer's assignment (``SalesLine.owner_id``).
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping


PAGE = 1000


def plain_name(value: Any) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in str(value or "")).split())


class RepCredit:
    def __init__(self, assigned: Mapping[str, str] | None = None, names: Mapping[str, str] | None = None):
        """``assigned``: customer id -> team member id. ``names``: team member id -> name."""
        self.assigned = {c: r for c, r in (assigned or {}).items() if r}
        self.names = {k: plain_name(v) for k, v in (names or {}).items()}
        found: dict[str, list[str]] = {}
        for person, name in self.names.items():
            if name:
                found.setdefault(name.casefold(), []).append(person)
        # Two people with one name are two lines in a report, so their labels must differ.
        self._twins = {p: f"{self.names[p]} (#{p[:4]})" for people in found.values() if len(people) > 1 for p in people}
        self._people = {name: people[0] for name, people in found.items() if len(people) == 1}

    def of(self, customer_id: str, on_invoice: Any) -> tuple[str, str]:
        """(key, name): "user:<id>", "name:<text>", or "" when nobody is credited."""
        name = plain_name(on_invoice)[:80]
        person = self._people.get(name.casefold()) if name else self.assigned.get(customer_id)
        if person:
            return f"user:{person}", self._twins.get(person) or self.names.get(person) or "Assigned rep"
        return (f"name:{name}", name) if name else ("", "")

    def name(self, customer_id: str, on_invoice: Any) -> str:
        return self.of(customer_id, on_invoice)[1]

    def stamp(self) -> str:
        """Changes whenever an answer could change; for cache keys."""
        return repr((sorted(self.assigned.items()), sorted(self.names.items())))


def every_row(db: Any, company_id: str, table: str, columns: str, order: str) -> list[dict]:
    """All of a company's rows: the database answers with at most 1,000 at a time."""
    found: list[dict] = []
    while True:
        page = (db.table(table).select(columns).eq("company_id", company_id).order(order)
                .range(len(found), len(found) + PAGE - 1).execute().data)
        if not isinstance(page, list):
            raise ValueError("Source returned no row list")
        found.extend(r for r in page if isinstance(r, dict))
        if len(page) < PAGE:
            return found


def load_rep_credit(db: Any, company_id: str) -> RepCredit:
    """Raises when it cannot be read: a sale credited to the wrong person is worse than no report."""
    def rows(table: str, columns: str, order: str) -> Iterable[dict]:
        return every_row(db, company_id, table, columns, order)
    return RepCredit(
        {str(r["qb_customer_id"]): str(r.get("assigned_rep_id") or "")
         for r in rows("accounts", "qb_customer_id,assigned_rep_id", "qb_customer_id") if r.get("qb_customer_id")},
        {str(u["id"]): str(u.get("full_name") or u.get("email") or "Rep")
         for u in rows("users", "id,full_name,email", "id") if u.get("id")})
