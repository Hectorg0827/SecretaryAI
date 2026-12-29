"""Render a synthetic report PDF in finished non-root backend container."""
from __future__ import annotations

import asyncio
import base64
import io
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pypdf import PdfReader
from app.reporting.exports import export_pdf


async def verify() -> None:
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise RuntimeError("PDF verification must run as non-root app user")
    result = await export_pdf({
        "columns": ["customer", "net_sales"],
        "rows": [["Synthetic & Co.", "123.45"], ['<img src="https://example.invalid/test">', "-12.34"]],
        "source": "quickbooks_online", "as_of": "2026-12-28", "currency": "USD",
        "scope": "customers", "accounting_reconciled": False,
    })
    raw = base64.b64decode(result["content_base64"], validate=True)
    if not raw.startswith(b"%PDF-") or result["mime"] != "application/pdf":
        raise RuntimeError("PDF format invalid")
    text = " ".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(raw)).pages)
    if "Synthetic & Co." not in text or "123.45" not in text or "Not reconciled" not in text:
        raise RuntimeError("PDF content missing")
    print("PASS: non-root offline PDF rendering and text extraction")


if __name__ == "__main__":
    asyncio.run(verify())
