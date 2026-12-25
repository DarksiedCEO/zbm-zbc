import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True
TESTS = Path(__file__).resolve().parent
for p in (TESTS.parent / "src", TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


@pytest.fixture(autouse=True)
def _fsync_is_counted(monkeypatch):
    """The tests kill processes, never the machine: what was written is there without fsync. test_02 checks that it is
    called."""
    import os

    calls = []
    monkeypatch.setattr(os, "fsync", calls.append)
    return calls


@pytest.fixture(autouse=True)
def _andres_tool_remembers_here(monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIT_DESK_MEMORY", str(tmp_path / "andre-remembers.json"))


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    import socket

    def refuse(*a, **k):
        raise RuntimeError("network access attempted in a test (not allowed)")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
