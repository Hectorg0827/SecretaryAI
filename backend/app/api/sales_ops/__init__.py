"""Sales team, order desk and customer service API (mounted at /api/sales-ops).

Tenant scope comes only from the verified user token. Sales reps see only
accounts and orders assigned to them. Anything that would reach a customer is
created as a draft in the approval queue (draft_and_wait); nothing here sends.
"""
from __future__ import annotations

from fastapi import APIRouter

from . import accounts_intel, contests, delivery, order_entry, orders, reports, service

router = APIRouter()
router.include_router(reports.router, prefix="/reports", tags=["sales-ops: reports"])
router.include_router(contests.router, prefix="/contests", tags=["sales-ops: contests"])
router.include_router(orders.router, prefix="/orders", tags=["sales-ops: order queue"])
router.include_router(order_entry.router, prefix="/order-entry", tags=["sales-ops: order entry"])
router.include_router(delivery.router, prefix="/delivery", tags=["sales-ops: delivery"])
router.include_router(service.router, prefix="/service", tags=["sales-ops: customer service"])
router.include_router(accounts_intel.router, prefix="/accounts", tags=["sales-ops: account intelligence"])
