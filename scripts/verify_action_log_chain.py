#!/usr/bin/env python3
"""Verify the tamper-evident action_log hash chain (read-only).

Runs public.verify_action_log_chain() for one company or for every company
inside a READ ONLY transaction and exits non-zero if any chain is broken.

    LIONBI_AUDIT_VERIFY_DSN=postgresql://... python3 scripts/verify_action_log_chain.py
    python3 scripts/verify_action_log_chain.py --company <uuid>

Use a read-only database login. The script never writes.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import uuid


async def verify(dsn: str, company: str | None) -> int:
    import asyncpg

    conn = await asyncpg.connect(dsn, timeout=10, command_timeout=60)
    broken = 0
    try:
        async with conn.transaction(readonly=True):
            if company:
                companies = [uuid.UUID(company)]
            else:
                companies = [r["company_id"] for r in await conn.fetch(
                    "SELECT DISTINCT company_id FROM public.action_log ORDER BY 1")]
            for cid in companies:
                row = await conn.fetchrow(
                    "SELECT * FROM public.verify_action_log_chain($1::uuid)", cid)
                if row["ok"]:
                    print(f"OK     {cid}  rows={row['rows_checked']}")
                else:
                    broken += 1
                    print(f"BROKEN {cid}  at seq={row['first_broken_seq']}: {row['problem']}")
    finally:
        await conn.close()
    print(f"{len(companies)} chain(s) checked, {broken} broken")
    return 1 if broken else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--company", help="Only verify this company id")
    parser.add_argument("--dsn", default=os.getenv("LIONBI_AUDIT_VERIFY_DSN", ""))
    args = parser.parse_args()
    if not args.dsn:
        print("Set LIONBI_AUDIT_VERIFY_DSN (a read-only login) or pass --dsn", file=sys.stderr)
        return 2
    return asyncio.run(verify(args.dsn, args.company))


if __name__ == "__main__":
    sys.exit(main())
