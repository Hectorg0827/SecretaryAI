"""Connector errors the API reports to the user in plain words."""


class QuickBooksNotConnected(RuntimeError):
    """This company has not connected QuickBooks: a setup step, not an outage."""

    def __init__(self) -> None:
        super().__init__("No QB connector configured")
