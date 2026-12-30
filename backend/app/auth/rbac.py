"""
Role-Based Access Control.
Departmental finance roles are staging-invitable with exact read-only scopes;
the database role constraint and owner-verified invite flow gate assignment.
"""
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

from app.auth.jwt import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": {
        "view_all", "manage_users", "approve_actions", "manage_billing",
        "view_financials", "trigger_actions", "run_reports", "draft_purchase_orders",
        "view_inventory", "view_orders", "view_customers", "view_own_accounts",
        "view_dashboard", "manage_inventory", "view_finance_workspace", "view_pricing",
        "use_team_workspace", "manage_team_tasks", "manage_knowledge",
        "manage_compliance", "enter_orders",
    },
    "manager": {
        "view_all", "approve_actions", "trigger_actions", "view_financials",
        "run_reports", "draft_purchase_orders", "view_inventory", "view_orders",
        "view_customers", "view_own_accounts", "view_dashboard", "manage_inventory",
        "view_finance_workspace", "view_pricing",
        "use_team_workspace", "manage_team_tasks", "manage_knowledge",
        "manage_compliance", "enter_orders",
    },
    "sales_rep": {
        "view_own_accounts", "view_inventory", "use_team_workspace",
    },
    "back_office": {
        "view_inventory", "view_orders", "run_reports", "view_customers",
        "draft_purchase_orders", "use_team_workspace",
        # Review orders in order entry. Sales reps and warehouse never have it.
        "enter_orders",
    },
    "viewer": {
        "view_dashboard",
    },
    # Deliberately no view_all, view_financials, action or connector rights.
    # These identities must not inherit the broad back_office permissions.
    # The team workspace (own tasks, company documents) holds no finance data.
    "finance_controller": {"view_finance_workspace", "use_team_workspace"},
    "ar_specialist": {"view_finance_workspace", "use_team_workspace"},
    "ap_specialist": {"view_finance_workspace", "use_team_workspace"},
    "pricing_billbacks": {"view_finance_workspace", "view_pricing", "use_team_workspace"},
    # Department staff roles (2026-12-21). Each is least-privilege and is also
    # confined to an explicit endpoint allowlist by DepartmentRoleBoundary
    # middleware, so a legacy route that only authenticates cannot leak data.
    # warehouse: receipts, inbound purchase orders, stock and pick/count tools.
    "warehouse": {"view_inventory", "view_orders", "use_team_workspace"},
    # compliance: the Compliance page, its records, tasks and company docs.
    # Confirming a legal rule still needs approve_actions (owner/manager).
    "compliance": {"view_compliance_calendar", "manage_compliance", "use_team_workspace"},
    # accounting: AR/AP document counts only (finance scopes ar + ap).
    "accounting": {"view_finance_workspace", "use_team_workspace"},
}


def get_current_user(token: str = Depends(oauth2_scheme)) -> dict:
    from app.auth.jwt import is_token_revoked
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    # Only full user-session tokens may act as a user. Special-purpose tokens
    # signed with the same secret (2FA pre-auth "2fa_pending", connector
    # "connector") must never resolve here — previously a pre-auth token could
    # call /auth/2fa/setup + /verify and overwrite the victim's TOTP secret.
    # Tokens issued before the scope claim existed carry no "scope" and are
    # treated as "access" so existing sessions keep working.
    if payload.get("scope", "access") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token is not valid for this endpoint",
            headers={"WWW-Authenticate": "Bearer"},
        )
    jti = payload.get("jti")
    try:
        revoked = bool(jti and is_token_revoked(jti, payload.get("iat")))
        # Legacy user JWTs without a JTI cannot be safely checked.
        if not jti:
            revoked = True
    except Exception as exc:
        from app.auth.jwt import RevocationStoreUnavailable
        if not isinstance(exc, RevocationStoreUnavailable):
            raise
        raise HTTPException(status_code=503, detail="Authentication temporarily unavailable") from exc
    if revoked:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload


def require_permission(permission: str):
    def checker(user: dict = Depends(get_current_user)) -> dict:
        role = user.get("role", "viewer")
        allowed = ROLE_PERMISSIONS.get(role, set())
        # Permission checks are exact. "view_all" describes the user's read
        # scope within their tenant, not a wildcard for administrative writes.
        # In particular, managers must never inherit owner-only permissions
        # such as manage_users or manage_billing through "view_all".
        if permission not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{role}' does not have permission: {permission}",
            )
        return user
    return checker
