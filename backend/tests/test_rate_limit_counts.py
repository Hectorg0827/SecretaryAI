"""The request limit counts every request, and strangers do not share one allowance."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware import rate_limit


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(rate_limit.RATE_LIMITS, "default", (3, 2))
    app = FastAPI()

    @app.get("/api/thing")
    def thing():
        return {}

    app.add_middleware(rate_limit.RateLimitMiddleware, redis_url="redis://localhost:6379/0")
    return app


def test_every_request_in_the_same_second_is_counted(client):
    codes = [TestClient(client).get("/api/thing").status_code for _ in range(7)]
    assert codes == [200] * 5 + [429] * 2


def test_one_visitor_cannot_use_up_anothers_allowance(client):
    for _ in range(7):
        TestClient(client, client=("10.0.0.1", 1)).get("/api/thing")
    assert TestClient(client, client=("10.0.0.2", 1)).get("/api/thing").status_code == 200
