"""Decision 0052's failure paths, through an MCP client in process and a scripted HTTP fleet:
a dead replica, a replica off this machine, and a telemetry stream that is cut."""

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
from mcp import Client

from ullm.mcp import server as mcp_server
from ullm.mcp.server import build
from ullm.telemetry import events as ev

ROUTER = "http://127.0.0.1:9000"
LIVE, DEAD, REMOTE = "127.0.0.1:9001", "127.0.0.1:9002", "10.0.0.5:9003"
KV = {"num_blocks": 8, "block_size": 16, "free": 8, "in_use": 0, "cached": 0, "empty_slots": 0}
HEALTH = {"alive": True, "in_flight": 0, "waiting": 0, "running": 0, "kv": {**KV, "evictions": 0}}
LIMITS = {"max_num_seqs": 16, "max_in_flight": 64}
HELLO = ev.Hello(
    t=0.0,
    replica="r1",
    model="fake",
    source="engine",
    version="0",
    commit=None,
    epoch_unix_ms=0,
    limits=ev.Limits(max_num_seqs=16, max_prefill_tokens=64, max_model_len=64),
    kv=ev.KvInfo(block_size=16, num_blocks=8, capacity_tokens=128),
    machine=None,
)


def _sse(*events: ev.Event) -> bytes:
    frame = ev.Frame(replica=LIVE, seq=0, t=1.0, events=list(events))
    return f"data: {frame.model_dump_json()}\n\n".encode()


class Fleet:
    """A router on 9000 naming three replicas; ``DEAD`` refuses every connection."""

    def __init__(self, streams: list[bytes] | None = None) -> None:
        self.seen: list[httpx2.Request] = []
        self.streams = streams or []

    def __call__(self, req: httpx2.Request) -> httpx2.Response:
        self.seen.append(req)
        host, path = f"{req.url.host}:{req.url.port}", req.url.path
        if host == DEAD:
            raise httpx2.ConnectError("refused", request=req)
        if host == "127.0.0.1:9000" and path == "/health":
            return httpx2.Response(
                200,
                json={
                    "replicas": [
                        {"addr": a, "healthy": a != DEAD, "in_flight": 0, "breaker": "closed"}
                        for a in (LIVE, DEAD, REMOTE)
                    ]
                },
            )
        if path == "/telemetry/stream":
            if not self.streams:
                return httpx2.Response(503)
            return httpx2.Response(200, content=self.streams.pop(0))
        if path == "/health":
            return httpx2.Response(200, json=HEALTH)
        if path == "/admin/limits":
            return httpx2.Response(200, json=LIMITS)
        if path == "/metrics":
            return httpx2.Response(200, text="ullm_x 1.0\n")
        return httpx2.Response(404)


def _with(fleet: Fleet, test: Callable[[Client], Any]) -> None:
    async def main() -> None:
        async with (
            httpx2.AsyncClient(transport=httpx2.MockTransport(fleet)) as http,
            Client(build(ROUTER, Path("/nonexistent"), http)) as client,
        ):
            await test(client)

    asyncio.run(asyncio.wait_for(main(), timeout=20))


async def _call(client: Client, name: str, **arguments: Any) -> Any:
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    content = result.structured_content
    return content["result"] if set(content) == {"result"} else content


def test_a_dead_replica_is_reported_and_the_others_still_answer() -> None:
    async def test(client: Client) -> None:
        kv = {r["replica"]: r for r in await _call(client, "kv")}
        assert kv[f"http://{LIVE}"]["kv"]["num_blocks"] == 8
        assert kv[f"http://{LIVE}"]["error"] is None
        assert "cannot reach" in kv[f"http://{DEAD}"]["error"]
        assert kv[f"http://{DEAD}"]["kv"] is None

        config = {r["replica"]: r for r in (await _call(client, "config"))["replicas"]}
        assert config[f"http://{LIVE}"]["limits"] == LIMITS
        assert config[f"http://{DEAD}"]["limits"] is None
        assert "cannot reach" in config[f"http://{DEAD}"]["error"]

        metrics = await _call(client, "metrics", prefix="ullm_")
        assert {s["target"] for s in metrics["samples"]} == {"router", f"http://{LIVE}"}
        assert list(metrics["errors"]) == [f"http://{DEAD}"]

    _with(Fleet(), test)


def test_a_replica_off_this_machine_is_never_listed_or_called() -> None:
    fleet = Fleet()

    async def test(client: Client) -> None:
        config = await _call(client, "config")
        listed = [r["replica"] for r in config["replicas"]]
        assert listed == [f"http://{LIVE}", f"http://{DEAD}"]
        await _call(client, "kv")
        await _call(client, "metrics")
        refused = await client.call_tool(
            "set_limits", {"replica": f"http://{REMOTE}", "max_num_seqs": 2}
        )
        assert refused.is_error

    _with(fleet, test)
    assert all(r.url.host != "10.0.0.5" for r in fleet.seen)


def test_the_follower_connects_again_after_a_cut(monkeypatch: Any) -> None:
    monkeypatch.setattr(mcp_server, "RECONNECT_S", 0.05)
    arrived = ev.ReqArrived(t=1.0, rid="r1-0", prompt_tokens=3, max_tokens=4)
    fleet = Fleet(streams=[_sse(HELLO), _sse(HELLO, arrived)])

    async def test(client: Client) -> None:
        for _ in range(200):
            report = await _call(client, "requests")
            if report["active"]:
                break
            await asyncio.sleep(0.02)
        assert [(r["rid"], r["replica"]) for r in report["active"]] == [("r1-0", f"http://{LIVE}")]

    _with(fleet, test)
    streams = [r for r in fleet.seen if r.url.path == "/telemetry/stream"]
    assert len(streams) >= 2
    assert fleet.streams == []
