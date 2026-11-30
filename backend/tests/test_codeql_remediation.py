"""Regression tests for PR #235 CodeQL security remediations.

Covers:
1. PBKDF2-HMAC-SHA256 key-stretching in account_security (_fingerprint, _reset_key).
2. O(n) linear-time email validation (_is_plausible_email) immune to '!@!.' ReDoS.
3. O(n) supplier-reference extraction in vendor_tracker immune to whitespace ReDoS.
4. CR/LF log-injection stripping in app.utils.log_safety.sanitize_log_value.
"""
from __future__ import annotations

import time
from datetime import date
from types import SimpleNamespace

from app.api.account_security import _fingerprint, _is_plausible_email, _reset_key
from app.intelligence.wholesale_distribution.logistics.pipeline import PurchaseOrder
from app.intelligence.wholesale_distribution.logistics.vendor_tracker import VendorResponseParser
from app.utils.log_safety import sanitize_log_value


def test_pbkdf2_digests_are_salted_and_hide_inputs():
    raw_token = "secret-reset-token-value-1234567890"
    pw_hash = "$2b$12$abcdefghijklmnopqrstuv1234567890123456789012345678901"
    fp = _fingerprint(pw_hash)
    rk = _reset_key(raw_token)
    assert raw_token not in rk
    assert pw_hash not in fp
    assert len(fp) == 64
    assert rk.startswith("lionbi_password_reset:")
    # Domain separation: identical input bytes produce distinct digests.
    assert _fingerprint("same-value") not in _reset_key("same-value")


def test_plausible_email_linear_and_redos_resistant():
    assert _is_plausible_email("pilot@example.com") is True
    assert _is_plausible_email("a.b+1@sub.domain.co") is True
    assert _is_plausible_email("no-at-sign.com") is False
    assert _is_plausible_email("two@@example.com") is False
    assert _is_plausible_email("bad@.example.com") is False
    assert _is_plausible_email("bad@example..com") is False
    assert _is_plausible_email("space in@example.com") is False

    # Pathological input flagged by CodeQL py/polynomial-redos ('!@!.' + '!.' * N + ' ')
    adversarial = "!@!." + ("!." * 100) + " "
    t0 = time.perf_counter()
    assert _is_plausible_email(adversarial) is False
    assert (time.perf_counter() - t0) < 0.05


def test_vendor_tracker_supplier_ref_linear_and_redos_resistant():
    parser = VendorResponseParser()
    po = PurchaseOrder(
        po_number="PO-2026-01",
        supplier_id="sup-1",
        supplier_name="Bodega Test",
        supplier_email="orders@bodega.example",
        ship_to_address="123 Warehouse Blvd",
        payment_terms="Net 30",
        requested_ship_date="2026-12-10",
    )
    ok = parser.parse(
        po=po,
        subject="PO-2026-01 confirmed",
        body="Confirmed! Our order: SUP-8841-A will ship 2026-12-12.",
    )
    assert ok.supplier_ref == "sup-8841-a"

    es = parser.parse(
        po=po,
        subject="PO-2026-01",
        body="Confirmado, pedido #PED-992 listo.",
    )
    assert es.supplier_ref == "ped-992"

    # Pathological whitespace string flagged by CodeQL py/polynomial-redos
    adversarial_body = "Confirmed ref" + (" " * 50_000) + "!!!"
    t0 = time.perf_counter()
    res = parser.parse(po=po, subject="PO-2026-01", body=adversarial_body)
    assert res.supplier_ref == ""
    assert (time.perf_counter() - t0) < 0.2


def test_sanitize_log_value_strips_crlf_and_bounds_length():
    injected = "draft-123\r\nINFO root: forged=true\n" + ("x" * 300)
    cleaned = sanitize_log_value(injected, max_len=60)
    assert "\r" not in cleaned
    assert "\n" not in cleaned
    assert len(cleaned) == 60
    assert sanitize_log_value(None) == "none"
