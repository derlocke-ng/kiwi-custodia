"""The tunnel's DNS stub: a program in one box cannot use it up for the others."""

from __future__ import annotations

import importlib.util
import socket
import struct
import threading
import time
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "containers" / "tunnel" / "dnsstub.py"
spec = importlib.util.spec_from_file_location("kc_dnsstub", SRC)
assert spec and spec.loader
stub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stub)

QUERY = struct.pack("!6H", 7, 0x0100, 1, 0, 0, 0) + b"\x01a\x00\x00\x01\x00\x01"


def _free_port() -> int:
    with socket.socket() as s, socket.socket(type=socket.SOCK_DGRAM) as u:
        s.bind(("127.0.0.1", 0))
        u.bind(s.getsockname())
        return s.getsockname()[1]


@pytest.fixture
def running(monkeypatch):
    """The stub on a free port, its exit held up until `let_go` is set."""
    let_go, active = threading.Event(), []

    def resolve(query, _socks, _upstream):
        active.append(1)
        try:
            let_go.wait(5)
            return query
        finally:
            active.pop()

    monkeypatch.setattr(stub, "resolve", resolve)
    monkeypatch.setattr(stub, "WORKERS", 4)
    monkeypatch.setattr(stub, "QUERY_SECONDS", 0.3)
    port = _free_port()
    for serve in (stub.serve_udp, stub.serve_tcp):
        threading.Thread(target=serve, args=("127.0.0.1", None, None, port), daemon=True).start()
    time.sleep(0.2)
    return port, let_go, active


def _ask_tcp(port: int) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=3) as s:
        s.sendall(struct.pack("!H", len(QUERY)) + QUERY)
        return s.recv(512)[2:]


def test_a_udp_flood_takes_its_slots_and_no_more(running):
    port, let_go, active = running
    u = socket.socket(type=socket.SOCK_DGRAM)
    u.settimeout(3)
    before = threading.active_count()
    for _ in range(300):
        u.sendto(QUERY, ("127.0.0.1", port))
    time.sleep(0.2)
    assert len(active) == 4 and threading.active_count() <= before + 4
    let_go.set()
    assert _ask_tcp(port) == QUERY, "TCP has slots of its own"
    time.sleep(0.2)
    u2 = socket.socket(type=socket.SOCK_DGRAM)
    u2.settimeout(3)
    u2.sendto(QUERY, ("127.0.0.1", port))
    assert u2.recv(512) == QUERY, "and afterwards it answers as before"


def test_clients_that_connect_and_say_nothing_hold_it_for_a_moment(running):
    port, let_go, _active = running
    let_go.set()
    idle = [socket.create_connection(("127.0.0.1", port), timeout=3) for _ in range(20)]
    time.sleep(0.6)
    assert _ask_tcp(port) == QUERY
    for s in idle:
        s.close()


def test_no_thread_to_be_had_drops_the_query_and_keeps_the_stub(monkeypatch):
    slots = stub.Slots(1)

    def cannot(self):
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as m:
        m.setattr(stub.threading.Thread, "start", cannot)
        assert slots.start(print) is False
    done = threading.Event()
    assert slots.start(done.set) and done.wait(2), "its slot came back"
