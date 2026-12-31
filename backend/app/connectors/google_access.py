"""How our Google connectors use the permission a company gave us."""
from __future__ import annotations

import re


def credentials_from(saved: dict):
    """
    Credentials with exactly the permissions the person approved.

    Never list permissions here. Google refuses the whole request when a renewal
    names one it did not grant, even a smaller one (gmail.readonly when
    gmail.modify was approved). Without a list, Google renews what was approved.
    """
    from google.oauth2.credentials import Credentials

    return Credentials.from_authorized_user_info(saved)


def _code(value: object) -> str:
    text = str(value or "")
    return text if re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", text) else ""


def failure_reason(exc: BaseException) -> str:
    """Google's own error code for the log, such as "403 accessNotConfigured".

    Only short codes: Google's sentences can contain addresses or message text.
    """
    parts = [type(exc).__name__]
    status = getattr(getattr(exc, "resp", None), "status", None)      # Gmail and Sheets answers
    if status:
        parts.append(_code(status))
        details = getattr(exc, "error_details", None)
        first = details[0] if isinstance(details, list) and details and isinstance(details[0], dict) else {}
        parts.append(_code(first.get("reason")))
    elif len(getattr(exc, "args", ())) > 1 and isinstance(exc.args[1], dict):   # sign-in renewal
        parts.append(_code(exc.args[1].get("error")))
    return " ".join(p for p in parts if p)
