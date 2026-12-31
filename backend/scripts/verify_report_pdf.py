"""Make one made-up report PDF inside the finished backend container."""
from __future__ import annotations

import asyncio
import base64
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pypdf import PdfReader

from app.reporting.exports import export_pdf

RESULT = {
    "report": "sales", "columns": ["customer", "net_sales"],
    "rows": [["Example & Co.", "1123.45"], ['<img src="https://example.invalid/x">', "-12.34"]],
    "total": ["", "1111.11"], "notes": [{"code": "sales_basis", "count": 0}], "own_customers": True,
    "read_at": "2026-12-28T10:00:00+00:00", "start": "2026-12-01", "end": "2026-12-28", "currency": "USD",
}


async def verify() -> None:
    if hasattr(os, "geteuid") and os.geteuid() == 0 and "--as-root" not in sys.argv:
        raise RuntimeError("Run this as the container's own user")
    file = await export_pdf(RESULT, "My report", "en")
    raw = base64.b64decode(file["content_base64"], validate=True)
    text = " ".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
    for part in ("My report", "Example & Co.", "1,123.45", "-12.34", "1,111.11", "Not reconciled", "<img"):
        if part not in text:
            raise RuntimeError(f"Missing from the PDF: {part}")
    print("PASS: report PDF made offline")


if __name__ == "__main__":
    asyncio.run(verify())
