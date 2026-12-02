"""``scripts/routed.sh`` (decision 0054) with two ``ullm serve --fake`` replicas: the router
it starts picks by the policy it names, and stopping the process group as ``bench.target``
does frees every port. Needs Go: ``make ci-router``."""

import os
import signal
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx2
import pytest

pytestmark = pytest.mark.router

ROOT = Path(__file__).resolve().parents[2]
BODY = {
    "messages": [{"role": "system", "content": "notes"}, {"role": "user", "content": "hi"}],
    "max_tokens": 4,
}


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _listening(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


@contextmanager
def _stack(policy: str) -> Iterator[tuple[httpx2.Client, list[int]]]:
    port, replicas = _port(), [_port(), _port()]
    proc = subprocess.Popen(
        ["scripts/routed.sh", str(port), policy, *map(str, replicas), "--", "--fake"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    client = httpx2.Client(base_url=f"http://127.0.0.1:{port}", timeout=10)
    try:
        deadline = time.monotonic() + 120
        while True:
            assert proc.poll() is None, f"routed.sh exited with {proc.returncode}"
            try:
                if client.get("/v1/models").status_code == 200:
                    break
            except httpx2.TransportError:
                pass
            assert time.monotonic() < deadline, "the stack never listed its models"
            time.sleep(0.2)
        yield client, [port, *replicas]
    finally:
        client.close()
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(30)


def _decisions(client: httpx2.Client) -> dict[str, int]:
    found = {}
    for line in client.get("/metrics").text.splitlines():
        if line.startswith("ullm_router_routing_decisions_total{"):
            kind = line.split('"')[1]
            found[kind] = int(line.rsplit(" ", 1)[1])
    return found


@pytest.mark.parametrize(
    ("policy", "want"),
    [
        ("round-robin", {"least-load": 0, "prefix": 0, "round-robin": 4}),
        ("prefix", {"least-load": 1, "prefix": 3, "round-robin": 0}),
    ],
)
def test_the_router_picks_by_the_policy_it_was_given(policy: str, want: dict[str, int]) -> None:
    with _stack(policy) as (client, _):
        model = client.get("/v1/models").json()["data"][0]["id"]
        before = _decisions(client)
        for _ in range(4):
            reply = client.post("/v1/chat/completions", json={**BODY, "model": model})
            assert reply.status_code == 200
        after = _decisions(client)
        assert {k: after[k] - before[k] for k in after} == want


def test_a_replica_port_already_in_use_is_refused() -> None:
    port, free = _port(), _port()
    with socket.socket() as stale:
        stale.bind(("127.0.0.1", 0))
        stale.listen()
        busy = stale.getsockname()[1]
        done = subprocess.run(
            ["scripts/routed.sh", str(port), "prefix", str(free), str(busy), "--", "--fake"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
    assert done.returncode == 1
    assert f"port {busy} is already in use" in done.stderr
    assert not any(_listening(p) for p in (port, free))


def test_stopping_the_group_frees_every_port() -> None:
    with _stack("round-robin") as (_, ports):
        assert all(_listening(p) for p in ports)
    assert not any(_listening(p) for p in ports)
