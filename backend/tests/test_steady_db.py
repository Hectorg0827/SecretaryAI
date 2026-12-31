"""One dropped database connection must not fail a whole page."""
from __future__ import annotations

import socket
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from supabase import create_client

from app.utils.steady_db import SteadyTransport, steady

# Shaped like a key because the library checks the shape; it opens nothing.
KEY = ".".join(["fake", "test", "key"])


class Database:
    """A tiny HTTP server. ``drop(n)`` makes it hang up on the next n requests."""

    def __init__(self):
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.lock, self.drops, self.seen, self.open = threading.Lock(), 0, [], []
        self.halfway = False
        threading.Thread(target=self._accept, daemon=True).start()

    def drop(self, count):
        with self.lock:
            self.drops = count

    def hang_up_idle(self):
        with self.lock:
            for conn in self.open:
                try:
                    conn.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            self.open = []

    def _accept(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with self.lock:
                self.open.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        data = b""
        try:
            while True:
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        return
                    data += chunk
                head, data = data.split(b"\r\n\r\n", 1)
                size = next((int(h.split(b":")[1]) for h in head.split(b"\r\n") if h.lower().startswith(b"content-length:")), 0)
                while len(data) < size:
                    data += conn.recv(65536)
                data = data[size:]
                with self.lock:
                    self.seen.append(head.split(b" ")[0].decode())
                    hang_up = self.drops > 0
                    self.drops -= hang_up
                if hang_up:
                    if self.halfway:
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\n\r\n[{")
                    return
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\n\r\n[{\"id\": 1}]")
        except OSError:
            pass
        finally:
            conn.close()


@pytest.fixture
def server():
    database = Database()
    yield database
    database.sock.close()


@pytest.fixture
def db(server):
    return steady(create_client(server.url, KEY))


def read(db):
    return db.table("users").select("id").execute().data


def test_a_page_of_reads_survives_every_connection_being_dropped(server, db):
    with ThreadPoolExecutor(9) as pool:
        assert list(pool.map(lambda _: read(db), range(9))) == [[{"id": 1}]] * 9
        server.hang_up_idle()
        assert list(pool.map(lambda _: read(db), range(9))) == [[{"id": 1}]] * 9


@pytest.mark.parametrize("halfway", [False, True])
def test_a_read_cut_off_midway_is_tried_once_more(server, db, halfway):
    server.halfway = halfway
    server.drop(1)
    assert read(db) == [{"id": 1}]
    assert server.seen == ["GET", "GET"]


def test_it_gives_up_after_the_second_try(server, db):
    server.drop(5)
    with pytest.raises(httpx.TransportError):
        read(db)
    assert len(server.seen) == 2


@pytest.mark.parametrize("write", [
    lambda db: db.table("notes").insert({"a": 1}).execute(),
    lambda db: db.table("notes").update({"a": 1}).eq("id", 1).execute(),
    lambda db: db.table("notes").delete().eq("id", 1).execute(),
    lambda db: db.rpc("record_ai_usage", {"a": 1}).execute(),
])
def test_a_write_is_never_repeated(server, db, write):
    server.drop(1)
    with pytest.raises(httpx.TransportError):
        write(db)
    assert len(server.seen) == 1


@pytest.mark.parametrize("method,error,tries", [
    ("POST", httpx.ConnectError("no line"), 2),   # nothing was sent
    ("POST", httpx.WriteError("cut"), 1),
    ("GET", httpx.WriteError("cut"), 2),
    ("GET", httpx.ReadTimeout("slow"), 1),        # slow is not dropped
])
def test_what_is_tried_again(method, error, tries):
    calls = []

    class Broken(httpx.BaseTransport):
        def handle_request(self, request):
            calls.append(request.method)
            raise error

    with pytest.raises(type(error)):
        SteadyTransport(Broken()).handle_request(httpx.Request(method, "http://db/"))
    assert len(calls) == tries


def test_a_compressed_answer_is_still_read_correctly():
    import gzip

    body = gzip.compress(b'[{"id": 1}]')
    inner = httpx.MockTransport(lambda _: httpx.Response(
        200, headers={"content-encoding": "gzip"}, stream=httpx.ByteStream(body)))
    with httpx.Client(transport=SteadyTransport(inner)) as client:
        assert client.get("http://db/").json() == [{"id": 1}]


def test_login_headers_and_time_limit_are_kept(server):
    client = create_client(server.url, KEY)
    before = client.postgrest.session
    headers, timeout, url = dict(before.headers), before.timeout, before.base_url
    after = steady(client).postgrest.session
    assert (dict(after.headers), after.timeout, after.base_url) == (headers, timeout, url)
    assert before.is_closed and not after.is_closed


def test_the_app_and_cost_tracking_use_steady_connections(monkeypatch, server):
    from types import SimpleNamespace
    from app.ai import usage
    from app.api import deps

    settings = SimpleNamespace(supabase_url=server.url, supabase_service_role_key=KEY)
    for module, name, make in ((deps, "_db_client", deps.get_db), (usage, "_db", usage._client)):
        monkeypatch.setattr(module, name, None)
        monkeypatch.setattr(module, "get_settings", lambda: settings)
        assert isinstance(make().postgrest.session._transport, SteadyTransport)
