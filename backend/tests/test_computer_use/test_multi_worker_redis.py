"""Issue #53 proof: Computer-Use sessions work across separate worker processes.

Real processes, real Redis, real HTTP — no mocks of the session store:

* a throwaway ``redis-server`` on a free port (never the shared one, never
  flushed by anything else);
* the real API under ``uvicorn --workers 2`` (the production Dockerfile
  setting) on another free port;
* a THIRD, separate Python process ("engine worker") that owns the session
  and blocks in ``request_approval`` exactly like a running CU engine.

The test then reads the session and approves it over HTTP against the
two-worker server. Every status read must succeed (requests are spread over
both uvicorn workers) and the engine process — which shares no memory with
either server worker — must receive the decision through Redis.

Skipped (reported as such) when ``redis-server`` is not installed.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[2]
COMPANY = "53535353-5353-4535-8535-535353535353"
OTHER_COMPANY = "54545454-5454-4545-8545-545454545454"
SESSION_ID = "cu-proof-53"

pytestmark = pytest.mark.skipif(shutil.which("redis-server") is None,
                                reason="redis-server binary not installed")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait(predicate, timeout=30.0, step=0.2):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if predicate():
                return True
        except Exception:
            pass
        time.sleep(step)
    return False


ENGINE_WORKER = textwrap.dedent(f"""
    import asyncio, sys
    from app.api.computer_use import _SessionState

    async def main():
        state = _SessionState({SESSION_ID!r}, "QuickBooks", "submit PO form", {COMPANY!r})
        await state.save()
        print("READY", flush=True)
        decision = await state.request_approval("cu_submit_form", "Submit purchase order")
        print("DECISION=" + decision, flush=True)

    asyncio.run(main())
""")


@pytest.fixture
def stack(tmp_path):
    redis_port, api_port = _free_port(), _free_port()
    redis_proc = subprocess.Popen(
        ["redis-server", "--port", str(redis_port), "--bind", "127.0.0.1",
         "--save", "", "--appendonly", "no", "--dir", str(tmp_path)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    env = dict(os.environ)
    env.update({
        "REDIS_URL": f"redis://127.0.0.1:{redis_port}/0",
        "COMPUTER_USE_ENABLED": "true",
        "BILLING_ENABLED": "false",
        "DEBUG": "true",
        "PYTHONPATH": str(BACKEND),
    })
    procs = [redis_proc]
    try:
        import redis as redis_lib
        r = redis_lib.Redis(port=redis_port)
        assert _wait(lambda: r.ping()), "throwaway redis did not start"
        api = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(api_port), "--workers", "2", "--log-level", "warning"],
            cwd=BACKEND, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        )
        procs.append(api)
        base = f"http://127.0.0.1:{api_port}"
        assert _wait(lambda: httpx.get(f"{base}/health", timeout=2).status_code > 0, 60), \
            "two-worker API did not start"
        yield {"base": base, "env": env, "procs": procs}
    finally:
        for p in reversed(procs):
            p.terminate()
        for p in reversed(procs):
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()


def _headers(company=COMPANY, role="owner"):
    from app.auth.jwt import create_access_token
    token = create_access_token({"sub": f"user-{role}", "company_id": company, "role": role})
    return {"Authorization": f"Bearer {token}"}


def test_session_poll_and_approval_cross_worker_processes(stack):
    base = stack["base"]
    engine = subprocess.Popen(
        [sys.executable, "-c", ENGINE_WORKER], cwd=BACKEND, env=stack["env"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    stack["procs"].append(engine)
    assert engine.stdout.readline().strip() == "READY"

    # The engine process is waiting; read status repeatedly so both uvicorn
    # workers serve requests. Every read must find the session (no 404s).
    url = f"{base}/api/computer-use/sessions/{SESSION_ID}"

    def waiting():
        resp = httpx.get(url, headers=_headers(), timeout=5)
        return resp.status_code == 200 and resp.json()["status"] == "waiting_approval"

    assert _wait(waiting, 20), "session never reached waiting_approval"
    approval_ids = set()
    for _ in range(12):
        resp = httpx.get(url, headers=_headers(), timeout=5)
        assert resp.status_code == 200, resp.text
        approval_ids.add(resp.json()["pending_approval"]["id"])
    assert len(approval_ids) == 1
    approval_id = approval_ids.pop()

    # Tenant isolation holds across workers.
    assert httpx.get(url, headers=_headers(OTHER_COMPANY), timeout=5).status_code == 403
    wrong = httpx.post(f"{base}/api/computer-use/approve", headers=_headers(OTHER_COMPANY),
                       json={"session_id": SESSION_ID, "approval_id": approval_id}, timeout=5)
    assert wrong.status_code == 403
    # Non-approvers cannot decide.
    assert httpx.post(f"{base}/api/computer-use/approve", headers=_headers(role="viewer"),
                      json={"session_id": SESSION_ID, "approval_id": approval_id},
                      timeout=5).status_code == 403

    resp = httpx.post(f"{base}/api/computer-use/approve", headers=_headers(),
                      json={"session_id": SESSION_ID, "approval_id": approval_id}, timeout=5)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"status": "approved"}

    out, _err = engine.communicate(timeout=30)
    assert "DECISION=approve" in out

    # Only the first decision can win.
    again = httpx.post(f"{base}/api/computer-use/reject", headers=_headers(),
                       json={"session_id": SESSION_ID, "approval_id": approval_id}, timeout=5)
    assert again.status_code in (400, 409)
