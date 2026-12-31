"""Extension point for outside partners (suppliers, brokers, customers).

NOT IN SCOPE. Team Link is internal-only: the database constrains
`team_link_requests.audience` to 'internal', and every route resolves both
sides inside the authenticated company. Sharing with outside partners is an
open product question (consent, contracts, data-processing terms, external
communication approval tier).

A future partner flow must:
  1. add a reviewed migration that widens the `audience` CHECK constraint;
  2. implement `resolve_partner_recipient` with verified partner identities;
  3. route delivery through the external-communication approval tier
     (DRAFT AND WAIT) rather than the internal delivery path.
"""
from __future__ import annotations

SUPPORTED_AUDIENCES = frozenset({"internal"})


class PartnerSharingNotSupported(PermissionError):
    pass


def resolve_partner_recipient(*_args, **_kwargs):
    raise PartnerSharingNotSupported("Sharing with outside partners is not available")


def require_internal(audience: str) -> str:
    if audience not in SUPPORTED_AUDIENCES:
        raise PartnerSharingNotSupported("Sharing with outside partners is not available")
    return audience
