"""Shared outcome for "are these keys good?" checks against outside services."""


class KeysRejected(Exception):
    """The provider answered and refused the keys. The message is safe to show."""
