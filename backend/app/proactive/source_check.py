"""Check the fixed public sources without connecting to an app, tenant or model."""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

import httpx

from .engine import Plan, initial
from .research import INDEXES, REFERENCE_PDFS, PublicReader, index_changes


def check(reader, name):
    """Exercise the same reader, baseline, and PDF limits as a regular scan."""
    result = {"source": name, "status": "FAIL", "links": 0, "pdf_read": 0}
    try:
        links = [] if name in REFERENCE_PDFS else reader.read(name, INDEXES[name])
        result["links"] = len(links)
        if not links and name not in REFERENCE_PDFS:
            return dict(result, reason="empty index")
        if name != "Beverage Industry":
            data = initial()
            now = datetime.now(timezone.utc)
            plan = Plan(goal="Check agency coverage", state=name[:2], topic="notices")
            status = index_changes(data, plan, name, reader, now, now)
            result["pdf_read"] = sum(bool(v[1]) for v in data["baselines"][name].values())
            if "unavailable" in status:
                return dict(result, reason="partial PDF coverage")
        return dict(result, status="PASS")
    except httpx.HTTPStatusError as exc:
        return dict(result, reason=f"HTTP {exc.response.status_code}")
    except (httpx.RequestError, ValueError) as exc:
        # No remote content, URLs, exceptions or redirect targets in shared logs.
        categories = {"Unsupported response", "Response too large", "Expected index",
                      "Unsupported index encoding", "No matching listings", "Index exceeds listing limit",
                      "Batch budget exhausted", "Expected PDF", "Could not read document"}
        return dict(result, reason=str(exc) if str(exc) in categories else type(exc).__name__)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-only", action="store_true", help="Record network conditions on a CI runner.")
    args = parser.parse_args()
    reader = PublicReader(True)
    failures = 0
    for name in INDEXES:
        report = check(reader, name)
        print(json.dumps(report), flush=True)
        if report["status"] != "PASS":
            failures += 1
            if args.report_only:
                print(f"::warning::{name} did not pass on this runner. Verify pilot coverage separately.")
    print(f"Complete public reads: {len(INDEXES)-failures}/{len(INDEXES)}. No watch created or updated.")
    return int(bool(failures) and not args.report_only)


if __name__ == "__main__":
    raise SystemExit(main())
