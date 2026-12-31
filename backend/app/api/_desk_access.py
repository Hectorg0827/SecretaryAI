"""Live role check shared by the pricing desk and rate-change endpoints.

The role in the session is compared with the current database row on every
request, so someone whose role changed loses access at once.
"""
from __future__ import annotations

import logging

from fastapi import Depends, HTTPException

from app.api.deps import get_db
from app.auth.rbac import get_current_user

log = logging.getLogger(__name__)

LEADERS = frozenset({"owner", "manager"})
PRICING = LEADERS | {"pricing_billbacks"}
VIEWERS = PRICING | {"compliance", "finance_controller"}
POSTERS = PRICING | {"compliance"}
SEES_COSTS = PRICING | {"finance_controller"}


def desk_user(roles: frozenset[str]):
    def check(user: dict = Depends(get_current_user), db=Depends(get_db)) -> dict:
        company_id, user_id, role = user.get("company_id"), user.get("sub"), user.get("role")
        if not company_id or not user_id or role not in roles:
            raise HTTPException(status_code=403, detail="Your role cannot do this")
        try:
            rows = (db.table("users").select("id,company_id,role,is_active").eq("id", user_id)
                    .eq("company_id", company_id).limit(2).execute().data)
        except Exception as exc:
            log.warning("Pricing desk authorization unavailable")
            raise HTTPException(status_code=503, detail="Access could not be checked. Try again") from exc
        if (not isinstance(rows, list) or len(rows) != 1 or rows[0].get("role") != role or rows[0].get("is_active") is not True
                or str(rows[0].get("company_id")) != str(company_id) or str(rows[0].get("id")) != str(user_id)):
            raise HTTPException(status_code=403, detail="Your role cannot do this")
        return user
    return check
