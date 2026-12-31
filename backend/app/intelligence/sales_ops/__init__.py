"""Sales team, order desk and customer service engines.

Every engine here is deterministic and side-effect free: it takes records the
API layer already read for ONE tenant (and, for sales reps, already scoped to
the rep's own accounts) and returns plain dicts. Money and quantities are
exact ``Decimal`` values, serialized as strings. Missing source data is
reported as missing/unknown, never filled with zeros or guesses.
"""
