"""Server-configured tenant reporting pilot. No client may opt out."""
from uuid import UUID


def parse_company_ids(raw: str) -> frozenset[str]:
    if not isinstance(raw, str):
        raise ValueError("Invalid report cutover tenant list")
    if not raw.strip():
        return frozenset()
    ids = []
    for part in raw.split(","):
        value = part.strip()
        try:
            canonical = str(UUID(value))
        except (ValueError, AttributeError) as exc:
            raise ValueError("Invalid report cutover tenant identifier") from exc
        if value != canonical:
            raise ValueError("Report cutover tenant identifiers must be canonical UUIDs")
        ids.append(value)
    if len(ids) > 100 or len(set(ids)) != len(ids):
        raise ValueError("Duplicate or too many report cutover tenants")
    return frozenset(ids)


def reporting_only(settings, company_id: str) -> bool:
    return bool(getattr(settings, "secretaryai_report_only_acceptance_enabled", False) or
                (isinstance(company_id, str) and company_id in parse_company_ids(
                    getattr(settings, "secretaryai_report_cutover_company_ids", ""))))


def report_access_mode(settings, company_id: str) -> str:
    """Use verified reporting inside the normal production app shell."""
    from app.utils.deployment import deployed_environment
    if reporting_only(settings, company_id):
        return "verified_reports_only"
    if deployed_environment(settings) == "production":
        return "verified_reports"
    return "standard"
