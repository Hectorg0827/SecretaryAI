"""End-to-end check against a loopback PostgREST and the disposable CI PostgreSQL."""
import asyncio
from datetime import datetime, timezone
import os
import secrets
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
from fastapi import HTTPException
import httpx
import jwt
from postgrest import SyncPostgrestClient

from app.proactive.engine import Plan
from app.proactive.service import Store, run_due, watch_rows

PROJECT = "abcdefghijklmnopqrst"
URL = "http://127.0.0.1:38137"
COMPANY, OTHER, OWNER, PEER = (str(uuid4()) for _ in range(4))


async def setup():
    if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("SECRETARYAI_TEST_DATABASE_ONLY") != "1"
            or os.environ.get("PGHOST") != "localhost" or os.environ.get("PGDATABASE") != "sai"
            or os.environ.get("PGUSER") != "postgres" or os.environ.get("PGPORT") != "5432"):
        raise RuntimeError("Requires the disposable CI database")
    db = await asyncpg.connect(host="127.0.0.1", port=5432, user="postgres", database="sai",
                               password="postgres", ssl=False, timeout=5)
    password = secrets.token_hex(32)
    try:
        async with db.transaction():
            await db.execute("CREATE ROLE lola_ci_gateway NOINHERIT LOGIN PASSWORD '" + password + "'")
            await db.execute("GRANT anon,authenticated,service_role TO lola_ci_gateway")
            await db.execute("GRANT SELECT ON public.users, public.policy_rules, public.company_features TO service_role")
            await db.execute("INSERT INTO public.companies(id,name) VALUES ($1,'Synthetic A'),($2,'Synthetic B')",
                             COMPANY, OTHER)
            for uid, role in ((OWNER, "owner"), (PEER, "manager")):
                await db.execute("INSERT INTO public.users(id,company_id,email,hashed_password,role) "
                                 "VALUES ($1,$2,$3,'fixture',$4)", uid, COMPANY, uid + "@example.invalid", role)
            await db.execute("INSERT INTO lola_pilot.scope(project_ref,company_id) VALUES ($1,$2)", PROJECT, COMPANY)
        return password
    finally:
        await db.close()


def check(secret):
    def headers(role):
        token = jwt.encode({"role": role, "exp": int(datetime.now(timezone.utc).timestamp()) + 120},
                           secret, algorithm="HS256")
        return {"Authorization": "Bearer " + token}

    now = datetime.now(timezone.utc)
    cfg = SimpleNamespace(lola_watches_enabled=True, secretaryai_deployment_env="staging",
                          secretaryai_expected_supabase_project_ref=PROJECT, lola_watch_company_id=COMPANY,
                          lola_public_research_enabled=False)
    owner = dict(sub=OWNER, company_id=COMPANY, role="owner")
    with SyncPostgrestClient(URL, headers=headers("service_role")) as db:
        store = Store(db, owner, cfg)
        request_id = uuid4()
        plan = Plan(goal="Check supplier prices", state="NY", topic="pricing", focus="Sample")
        watch = store.create(plan, request_id, now)
        assert store.create(plan, request_id, now)["id"] == watch["id"]
        assert len(store.all()) == 1
        assert not Store(db, dict(sub=PEER, company_id=COMPANY, role="manager"), cfg).all()
        assert run_due(db, cfg, now, lambda **kw: None) == {"checked": 1, "stopped": 0, "unavailable": 0}
        current = store.one(watch["id"], 2)
        assert current["data"]["checked_at"]
        try:
            store.commit(watch)
        except HTTPException as exc:
            assert exc.status_code == 409
        else:
            raise AssertionError("Accepted a stale revision")
        with httpx.Client(base_url=URL, trust_env=False) as http:
            for role in ("anon", "authenticated", "service_role"):
                h = headers(role)
                assert http.get("/lola_watches", headers=h).status_code in (401, 403, 404)
                payload = dict(p_actor=OWNER, p_company=OTHER if role == "service_role" else COMPANY,
                               p_op="list", p_project=PROJECT, p_id=None, p_revision=None, p_values={})
                assert http.post("/rpc/lola_watch_access", headers=h, json=payload).status_code in (401, 403, 404)
        # Test the SQL receipt independently of interactive destructive authorization.
        assert watch_rows(db, cfg, OWNER, "remove", watch["id"], 2) == [{"id": watch["id"]}]
        assert store.all() == []
        print("PASS PostgREST create, retry, isolation, scheduled update, stale write and removal receipt")


async def main():
    password = await setup()
    secret = secrets.token_hex(40)
    process = await asyncio.create_subprocess_exec(
        os.path.join(os.environ["RUNNER_TEMP"], "lola-test", "postgrest"),
        env={"PGRST_DB_URI": f"postgres://lola_ci_gateway:{password}@127.0.0.1:5432/sai",
             "PGRST_SERVER_HOST": "127.0.0.1", "PGRST_SERVER_PORT": "38137", "PGRST_DB_ANON_ROLE": "anon",
             "PGRST_LOG_LEVEL": "error", "PGRST_JWT_SECRET": secret},
    )
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
            for _ in range(60):
                if process.returncode is not None:
                    raise RuntimeError("PostgREST exited early")
                try:
                    if (await client.get(URL + "/")).status_code == 200:
                        break
                except httpx.RequestError:
                    pass
                await asyncio.sleep(0.25)
            else:
                raise RuntimeError("PostgREST unavailable")
        await asyncio.to_thread(check, secret)
    finally:
        if process.returncode is None:
            process.terminate()
        await process.wait()


if __name__ == "__main__":
    asyncio.run(main())
