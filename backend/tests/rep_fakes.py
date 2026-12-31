"""A database that only knows which sales rep each customer is assigned to."""
from types import SimpleNamespace


class AssignmentsDB:
    def __init__(self, assigned=None, fail=False):
        self.assigned, self.fail = assigned or {}, fail

    def table(self, name):
        query = SimpleNamespace(name=name)
        for method in ("select", "eq", "is_", "order", "range", "limit"):
            setattr(query, method, lambda *_a, **_k: query)
        query.not_ = query

        def execute():
            if self.fail:
                raise RuntimeError("database offline")
            return SimpleNamespace(data=[{"qb_customer_id": c, "assigned_rep_id": r} for c, r in self.assigned.items()]
                                   if name == "accounts" else [])
        query.execute = execute
        return query
