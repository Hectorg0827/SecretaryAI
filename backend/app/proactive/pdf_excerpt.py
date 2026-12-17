"""Bounded public PDF text extraction subprocess. Never receives company data."""
import io
import itertools
import json
import logging
import sys


def main():
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (320 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
    logging.disable(logging.CRITICAL)
    from pypdf import PdfReader

    pdf = PdfReader(io.BytesIO(sys.stdin.buffer.read(2_500_001)))
    if pdf.is_encrypted:
        raise ValueError("Cannot read protected source")
    pages = [" ".join((p.extract_text() or "").split())[:4000] for p in itertools.islice(pdf.pages, 3)]
    if not any(len(p) >= 16 for p in pages):
        raise ValueError("No usable source text")
    print(json.dumps(pages))


if __name__ == "__main__":
    main()
