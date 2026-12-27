"""Connector errors the API reports to the user in plain words."""


class QuickBooksNotConnected(RuntimeError):
    """This company has not connected QuickBooks: a setup step, not an outage."""

    def __init__(self) -> None:
        super().__init__("No QB connector configured")


# What Lola's lookups answer when the cause is setup, not an outage.
NOT_CONNECTED_FOR_LOLA = (
    "[QUICKBOOKS NOT CONNECTED] These records come from QuickBooks, which this company has not connected yet. Say exactly "
    "that in the user's language; do not call it temporary or an outage. Say the owner can connect it in Settings, under "
    "Integrations. Do not invent figures."
)


def quickbooks_is_missing(exc: BaseException | None) -> bool:
    """True when this error, or the one that led to it, is QuickBooksNotConnected."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, QuickBooksNotConnected):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False
