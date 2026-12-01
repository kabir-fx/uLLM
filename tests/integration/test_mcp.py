"""Decision 0052 end to end: an MCP client launches ``ullm mcp`` on stdio, lists its tools and
calls each one against real ``ullm serve --fake`` processes, alone and behind the router."""

import asyncio
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from ullm.telemetry import events as ev

ROOT = Path(__file__).resolve().parents[2]
TOOLS = {"metrics", "requests", "kv", "config", "bench_summary", "set_limits"}
CHAT = {"model": "fake", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 4}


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


def _serve() -> tuple[subprocess.Popen[bytes], str]:
    port = _port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "ullm.cli", "serve", "--fake", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    _wait(f"{url}/health")
    return proc, url


@pytest.fixture
def replicas() -> Iterator[list[str]]:
    procs: list[subprocess.Popen[bytes]] = []
    try:
        urls = []
        for _ in range(2):
            proc, url = _serve()
            procs.append(proc)
            urls.append(url)
        yield urls
    finally:
        for proc in procs:
            proc.terminate()
            proc.wait(10)


def _mcp(url: str) -> Client:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "ullm.cli", "mcp", "--url", url, "--bench-dir", str(ROOT / "bench/results")],
        cwd=str(ROOT),
    )
    return Client(params)


async def _call(client: Client, name: str, **arguments: Any) -> Any:
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    content = result.structured_content
    return content["result"] if set(content) == {"result"} else content


async def _following(client: Client) -> None:
    deadline = time.monotonic() + 10
    while not (await _call(client, "requests"))["following"]:
        assert time.monotonic() < deadline, "the server never connected to the stream"
        await asyncio.sleep(0.1)


def _chat(url: str) -> None:
    r = httpx2.post(f"{url}/v1/chat/completions", json=CHAT, timeout=10)
    assert r.status_code == 200, r.text


def test_a_client_lists_the_tools_and_calls_each_on_one_replica(replicas: list[str]) -> None:
    url = replicas[0]

    async def main() -> None:
        async with _mcp(url) as client:
            tools = (await client.list_tools()).tools
            assert {t.name for t in tools} == TOOLS
            read_only = {t.name for t in tools if t.annotations and t.annotations.read_only_hint}
            assert read_only == TOOLS - {"set_limits"}
            await _following(client)
            _chat(url)
            await asyncio.sleep(0.3)  # one telemetry frame is about 67 ms

            recent = (await _call(client, "requests", limit=5))["recent"]
            assert [(r["replica"], r["reason"]) for r in recent] == [("r1", "length")]

            samples = await _call(client, "metrics", prefix="ullm_requests")
            assert samples
            assert {s["target"] for s in samples} == {url}

            [kv] = await _call(client, "kv")
            assert (kv["replica"], kv["alive"]) == (url, True)
            assert kv["kv"]["num_blocks"] > 0

            config = await _call(client, "config")
            assert config["router"] is None
            [replica] = config["replicas"]
            assert replica["limits"] == {"max_num_seqs": 16, "max_in_flight": 64}
            assert replica["hello"]["model"] == "fake"

            run = await _call(client, "bench_summary")
            assert run["summary"]
            assert (ROOT / "bench/results" / run["path"] / "summary.md").is_file()

            limits = await _call(client, "set_limits", replica=url, max_num_seqs=3)
            assert limits == {"max_num_seqs": 3, "max_in_flight": 64}
            refused = await client.call_tool("set_limits", {"replica": url, "max_num_seqs": 0})
            assert refused.is_error

    asyncio.run(asyncio.wait_for(main(), timeout=60))
    assert httpx2.get(f"{url}/admin/limits").json() == {"max_num_seqs": 3, "max_in_flight": 64}


async def _replayed_limits(router: str, replica: str) -> int:
    """The newest ``limits`` event the router's fan-in gives a new reader for ``replica``."""
    tag = replica.removeprefix("http://")
    async with (
        httpx2.AsyncClient() as http,
        http.stream("GET", f"{router}/telemetry/stream", timeout=10) as response,
    ):
        async for line in response.aiter_lines():
            if not line.startswith("data: "):
                continue
            frame = ev.Frame.model_validate_json(line.removeprefix("data: "))
            for event in frame.events:
                if frame.replica == tag and isinstance(event, ev.LimitsChanged):
                    return event.limits.max_num_seqs
    raise AssertionError("the stream ended")


@pytest.mark.router
def test_behind_the_router_each_replica_is_listed_and_set_alone(
    tmp_path: Path, replicas: list[str]
) -> None:
    binary = tmp_path / "ullm-router"
    subprocess.run(
        ["go", "build", "-o", str(binary), "./cmd/ullm-router"], cwd=ROOT / "router", check=True
    )
    port = _port()
    flags = [f for url in replicas for f in ("--replica", url.removeprefix("http://"))]
    router = subprocess.Popen(
        [str(binary), "--port", str(port), "--health-interval", "100ms", *flags],
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    a, b = replicas

    async def main() -> None:
        async with _mcp(url) as client:
            await _following(client)
            config = await _call(client, "config")
            assert [r["replica"] for r in config["router"]] == replicas
            assert [r["replica"] for r in config["replicas"]] == replicas
            assert all(r["hello"]["model"] == "fake" for r in config["replicas"])

            targets = {s["target"] for s in await _call(client, "metrics")}
            assert targets == {"router", a, b}

            await _call(client, "set_limits", replica=b, max_num_seqs=2, max_in_flight=7)
            await asyncio.sleep(0.3)
            config = await _call(client, "config")
            limits = {r["replica"]: r["limits"] for r in config["replicas"]}
            assert limits == {
                a: {"max_num_seqs": 16, "max_in_flight": 64},
                b: {"max_num_seqs": 2, "max_in_flight": 7},
            }
            assert await _replayed_limits(url, b) == 2

            for _ in range(3):
                _chat(url)
            await asyncio.sleep(0.3)
            recent = (await _call(client, "requests"))["recent"]
            assert len(recent) == 3
            assert {r["replica"] for r in recent} <= {
                a.removeprefix("http://"),
                b.removeprefix("http://"),
            }

            unknown = await client.call_tool("set_limits", {"replica": url, "max_num_seqs": 2})
            assert unknown.is_error

    try:
        _wait(f"{url}/health", ready='"healthy":true')
        asyncio.run(asyncio.wait_for(main(), timeout=60))
    finally:
        router.terminate()
        router.wait(10)
