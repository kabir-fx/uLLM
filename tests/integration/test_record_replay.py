"""Decision 0050 end to end: the real router records agent requests on their way to
``ullm serve --fake``, the converter turns its trace into workload D, and a recorded-pace
replay of it gets the prompt lengths the converter counted. Needs Go: ``make ci-router``."""

import asyncio
import json
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from bench.loadgen import recorded_loop
from bench.make_workload_a import TEMPLATE_KWARGS
from bench.make_workload_d import convert
from bench.schema import Capture

from ullm.runner.fake_runner import FakeTokenizer

pytestmark = pytest.mark.router

ROOT = Path(__file__).resolve().parents[2]
TOOLS = [{"type": "function", "function": {"name": "ls", "parameters": {"type": "object"}}}]
SYSTEM = {"role": "system", "content": "you are an agent"}
USER = {"role": "user", "content": "list the files"}
CALL = {
    "role": "assistant",
    "content": None,
    "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "ls", "arguments": "{}"}}],
}
RESULT = {"role": "tool", "tool_call_id": "c1", "content": "README.md"}


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait(url: str, ready: str = "") -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            r = httpx2.get(url, timeout=1)
            if r.status_code == 200 and ready in r.text:
                return
        except httpx2.HTTPError:
            pass
        time.sleep(0.1)
    raise TimeoutError(url)


@pytest.fixture
def replica() -> Iterator[int]:
    port = _port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "ullm.cli", "serve", "--fake", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait(f"http://127.0.0.1:{port}/health")
        yield port
    finally:
        proc.terminate()
        proc.wait(10)


def test_a_recorded_agent_session_replays_with_the_prompt_lengths_counted(
    tmp_path: Path, replica: int
) -> None:
    binary = tmp_path / "ullm-router"
    subprocess.run(
        ["go", "build", "-o", str(binary), "./cmd/ullm-router"], cwd=ROOT / "router", check=True
    )
    trace = tmp_path / "trace.jsonl"
    port = _port()
    router = subprocess.Popen(
        [
            str(binary),
            "--port",
            str(port),
            "--replica",
            f"127.0.0.1:{replica}",
            "--health-interval",
            "100ms",
            "--record",
            str(trace),
        ],
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait(f"http://127.0.0.1:{port}/health", ready='"healthy":true')
        turn_1 = {"model": "fake", "messages": [SYSTEM, USER], "tools": TOOLS, "max_tokens": 4}
        turn_2 = {**turn_1, "messages": [SYSTEM, USER, CALL, RESULT]}
        title = {"model": "fake", "messages": [USER], "stream": True, "max_tokens": 4}
        for body in (turn_1, title, turn_2):
            r = httpx2.post(f"http://127.0.0.1:{port}/v1/chat/completions", json=body, timeout=10)
            assert r.status_code == 200, r.text
    finally:
        router.send_signal(signal.SIGTERM)
        _, stderr = router.communicate(timeout=15)
    assert router.returncode == 0, stderr
    assert "the file holds prompt text" in stderr
    assert f"recorded 3 requests to {trace}" in stderr
    assert trace.stat().st_mode & 0o777 == 0o600

    capture = Capture(agent="test", model="fake", commit="none", tasks=("t",), script="none")
    lines = trace.read_text().splitlines()
    workload = convert(lines, capture, FakeTokenizer(), forbidden=())
    assert [(r.session, r.turn) for r in workload.requests] == [(1, 1), (2, 1), (1, 2)]
    assert workload.requests[2].messages == (SYSTEM, USER, CALL, RESULT)

    async def replay() -> list[tuple[int, int | None]]:
        async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{replica}") as client:
            sent = await recorded_loop(
                client, "fake", workload.requests, TEMPLATE_KWARGS, extra_body={}
            )
        assert all(s.error is None for s in sent), [s.error for s in sent]
        return [(s.usage.prompt_tokens, s.usage.cached_tokens) for s in sent if s.usage]

    usages = asyncio.run(replay())
    assert [p for p, _ in usages] == [r.prompt_tokens for r in workload.requests]
    assert all(c is not None for _, c in usages)
    assert json.loads(lines[0])["body"]["tools"] == TOOLS
