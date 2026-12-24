"""The owner's deploy guide must match what the app really needs."""
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.main import app
from app.api.deps import get_db
from app.services.entitlements import PLANS

ROOT = Path(__file__).resolve().parents[2]
GUIDE = (ROOT / "docs" / "DEPLOY_CHECKLIST.md").read_text(encoding="utf-8")


def test_every_newer_database_file_is_listed():
    files = [p.name for p in (ROOT / "backend" / "supabase" / "migrations").glob("*.sql") if p.name > "20261130"]
    assert files and [f for f in files if f not in GUIDE] == []


def test_the_payment_address_in_the_guide_exists():
    assert "/api/billing/webhook" in GUIDE and "<your-domain>/webhooks/stripe" not in GUIDE
    # An unsigned call is refused by the real endpoint; a wrong address is a 404.
    app.dependency_overrides[get_db] = MagicMock
    try:
        answer = TestClient(app, raise_server_exceptions=False).post("/api/billing/webhook", content=b"{}")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert answer.status_code != 404


def test_every_price_and_email_switch_is_explained():
    names = [f"STRIPE_PRICE_{p.upper()}_{t}" for p, plan in PLANS.items() if plan.is_public for t in ("MONTHLY", "YEARLY")]
    for name in [*names, "SECRETARYAI_EMAIL_DELIVERY_MODE", "SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED",
                 "CONDUCTOR_API_KEY", "CONDUCTOR_PUBLISHABLE_KEY"]:
        assert f"`{name}`" in GUIDE, name


def test_no_intuit_secret_in_the_setup_files():
    import re
    for name in ("QB_ONLINE_SETUP.md", "QB_ONLINE_READY.md", "scripts/setup_qbo.py", "scripts/start-mac.sh"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert not re.search(r"\b[A-Za-z0-9]{36,}\b", text), f"{name} may contain a real key"
