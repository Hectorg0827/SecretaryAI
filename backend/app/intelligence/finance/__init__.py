"""Read-only finance planning calculations (AP, cash forecast, margins, brand P&L).

Every module here is a pure, exact-Decimal calculation over source rows the
caller has already read from the tenant's own QuickBooks connection. Nothing
here calls a provider, writes to a database or sends a message. Results always
carry ``source_system``, ``as_of`` and an explicit ``accounting_reconciled:
False`` so nobody mistakes them for a certified statement.
"""
