"""Owner leadership tools: goals, watch items, background research,
business health, what-if scenarios and bottlenecks.

Every function takes the tenant's ``company_id`` from the authenticated
caller (never from a request body) and filters each query by it. Money and
quantity math is exact ``Decimal``; values leave as strings.
"""
