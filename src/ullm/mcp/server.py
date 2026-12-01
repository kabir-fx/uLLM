"""A4: an MCP server over the router or one replica, for a coding agent (decision 0052).

It runs as its own process on stdio and reaches uLLM only through HTTP, so it imports
nothing from ``core`` or ``runner``.
"""

import asyncio
import json
import logging
import math
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Final
from urllib.parse import urlsplit

import httpx2
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from prometheus_client.parser import text_string_to_metric_families
from pydantic import BaseModel, Field, ValidationError

from ullm.mcp.requests import RECENT, ActiveRequest, EndedRequest, Requests
from ullm.telemetry import events as ev

_log = logging.getLogger(__name__)

LOCAL_HOSTS: Final = ("127.0.0.1", "localhost")
RECONNECT_S: Final = 1.0
TIMEOUT_S: Final = 10.0

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
CONTROL = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)

INSTRUCTIONS = """\
Reads and controls a running uLLM: the router and its replicas, or one `ullm serve`.
`config` lists the replicas by URL; `set_limits` takes one of them.
`requests` lists only requests that arrived while this server was connected."""


def local_url(url: str) -> str:
    """``url`` without a trailing slash; ``ValueError`` unless it is ``http`` on this machine."""
    parts = urlsplit(url)
    if (
        parts.scheme != "http"
        or parts.hostname not in LOCAL_HOSTS
        or parts.username is not None
        or parts.port is None
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError(f"the URL must be http://127.0.0.1:<port> or localhost, got {url!r}")
    return url.rstrip("/")


class Run(BaseModel):
    path: str  # under the bench directory
    started: str
    commit: str | None
    summary: str


def latest_run(bench_dir: Path) -> Run | None:
    """The run whose ``env.json`` started last among those with a ``summary.md``."""
    newest: tuple[datetime, Run] | None = None
    for summary in bench_dir.glob("**/summary.md"):
        env_path = summary.parent / "env.json"
        if not env_path.is_file():
            continue
        env = json.loads(env_path.read_text())
        started = datetime.fromisoformat(env["started"])
        if newest is None or started > newest[0]:
            run = Run(
                path=summary.parent.relative_to(bench_dir).as_posix(),
                started=env["started"],
                commit=env.get("commit"),
                summary=summary.read_text(),
            )
            newest = (started, run)
    return None if newest is None else newest[1]


class Sample(BaseModel):
    target: str  # "router", or a replica's URL
    name: str
    labels: dict[str, str]
    value: float | None  # None for NaN or an infinity, which JSON cannot carry


class MetricsReport(BaseModel):
    samples: list[Sample]
    errors: dict[str, str]  # target -> why it could not be read


class RequestsReport(BaseModel):
    following: bool  # connected to the telemetry stream now
    active: list[ActiveRequest]
    recent: list[EndedRequest]


class ReplicaKv(BaseModel):
    replica: str
    error: str | None = None  # set when the replica could not be read; the rest is then None
    alive: bool | None = None
    in_flight: int | None = None
    waiting: int | None = None
    running: int | None = None
    kv: dict[str, int] | None = None  # KvUsage: num_blocks, block_size, free, in_use, ...


class Limits(BaseModel):
    max_num_seqs: int
    max_in_flight: int


class ReplicaConfig(BaseModel):
    replica: str
    error: str | None = None  # set when the replica could not be read
    limits: Limits | None
    hello: ev.Hello | None  # None until the stream has sent this replica's hello


class RouterReplica(BaseModel):
    replica: str
    healthy: bool
    in_flight: int
    breaker: str


class Config(BaseModel):
    url: str
    router: list[RouterReplica] | None  # None when the URL is one replica
    replicas: list[ReplicaConfig]


class _Fleet:
    """What the URL serves, read again on each call: a router names its replicas."""

    def __init__(self, url: str, http: httpx2.AsyncClient) -> None:
        self.url = url
        self._http = http

    async def get(self, url: str) -> Any:
        try:
            response = await self._http.get(url, timeout=TIMEOUT_S)
        except httpx2.HTTPError as e:
            raise ToolError(f"cannot reach {url}: {e!r}") from None
        if response.status_code not in (200, 503):  # a replica whose engine died says 503
            raise ToolError(f"{url} answered {response.status_code}: {response.text[:200]}")
        return response.json() if "json" in response.headers.get("content-type", "") else None

    def stream(self, url: str) -> AbstractAsyncContextManager[httpx2.Response]:
        return self._http.stream("GET", url, timeout=None)

    async def text(self, url: str) -> str:
        try:
            response = await self._http.get(url, timeout=TIMEOUT_S)
            response.raise_for_status()
        except httpx2.HTTPError as e:
            raise ToolError(f"cannot read {url}: {e!r}") from None
        return response.text

    async def post(self, url: str, body: dict[str, int]) -> Any:
        try:
            response = await self._http.post(url, json=body, timeout=TIMEOUT_S)
        except httpx2.HTTPError as e:
            raise ToolError(f"cannot reach {url}: {e!r}") from None
        if response.status_code != 200:
            raise ToolError(f"{url} refused: {response.text[:200]}")
        return response.json()

    async def router(self) -> list[RouterReplica] | None:
        health = await self.get(f"{self.url}/health")
        if not isinstance(health, dict) or "replicas" not in health:
            return None
        out = []
        for r in health["replicas"] or []:
            replica = f"http://{r['addr']}"
            try:
                local_url(replica)
            except ValueError:
                _log.warning("skipping replica %s: not on this machine", r["addr"])
                continue
            out.append(
                RouterReplica(
                    replica=replica,
                    healthy=r["healthy"],
                    in_flight=r["in_flight"],
                    breaker=r["breaker"],
                )
            )
        return out

    async def replicas(self) -> tuple[list[RouterReplica] | None, list[str]]:
        router = await self.router()
        return router, [self.url] if router is None else [r.replica for r in router]


async def follow(fleet: _Fleet, requests: Requests, state: dict[str, bool]) -> None:
    """Reads ``/telemetry/stream`` into ``requests`` for ever, connecting again after a cut.
    Each frame is folded under its replica's URL, the name every tool uses."""
    while True:
        try:
            router = await fleet.router()
            async with fleet.stream(f"{fleet.url}/telemetry/stream") as response:
                response.raise_for_status()
                state["following"] = True
                async for line in response.aiter_lines():
                    if line.startswith("data: "):
                        frame = ev.Frame.model_validate_json(line.removeprefix("data: "))
                        name = f"http://{frame.replica}" if router is not None else fleet.url
                        requests.fold(frame.model_copy(update={"replica": name}))
        except (httpx2.HTTPError, ToolError, ValidationError) as e:
            _log.info("telemetry stream from %s ended: %r", fleet.url, e)
        state["following"] = False
        await asyncio.sleep(RECONNECT_S)


def build(url: str, bench_dir: Path, http: httpx2.AsyncClient) -> MCPServer:
    url = local_url(url)
    fleet = _Fleet(url, http)
    requests = Requests()
    state = {"following": False}

    @asynccontextmanager
    async def lifespan(_: MCPServer) -> AsyncIterator[None]:
        task = asyncio.create_task(follow(fleet, requests, state))
        try:
            yield
        finally:
            task.cancel()

    server = MCPServer("ullm", instructions=INSTRUCTIONS, lifespan=lifespan)

    @server.tool(annotations=READ)
    async def metrics(prefix: str = "ullm_") -> MetricsReport:
        """Prometheus samples whose name starts with `prefix`, from the router and each
        replica. The router's own series start with `ullm_router_`. A target that cannot be
        read is listed in `errors`."""
        router, replicas = await fleet.replicas()
        targets = ([("router", url)] if router is not None else []) + [(r, r) for r in replicas]
        out, errors = [], {}
        for target, base in targets:
            try:
                text = await fleet.text(f"{base}/metrics")
            except ToolError as e:
                errors[target] = str(e)
                continue
            for family in text_string_to_metric_families(text):
                for s in family.samples:
                    if s.name.startswith(prefix):
                        value = s.value if math.isfinite(s.value) else None
                        out.append(Sample(target=target, name=s.name, labels=s.labels, value=value))
        return MetricsReport(samples=out, errors=errors)

    @server.tool(name="requests", annotations=READ)
    async def list_requests(
        limit: Annotated[int, Field(ge=1, le=RECENT)] = 20,
    ) -> RequestsReport:
        """Open requests on every replica, and the newest `limit` that ended, newest first.
        Only requests that arrived while this server followed the telemetry stream appear;
        `kv` gives exact counts."""
        return RequestsReport(
            following=state["following"], active=requests.active(), recent=requests.recent(limit)
        )

    @server.tool(annotations=READ)
    async def kv() -> list[ReplicaKv]:
        """Each replica's KV block pool (free, in use, cached, evictions) and load. A replica
        that cannot be read has only `error`."""
        _, replicas = await fleet.replicas()
        out = []
        for replica in replicas:
            try:
                h = await fleet.get(f"{replica}/health")
            except ToolError as e:
                out.append(ReplicaKv(replica=replica, error=str(e)))
                continue
            out.append(
                ReplicaKv(
                    replica=replica,
                    alive=h["alive"],
                    in_flight=h["in_flight"],
                    waiting=h["waiting"],
                    running=h["running"],
                    kv=h["kv"],
                )
            )
        return out

    @server.tool(annotations=READ)
    async def config() -> Config:
        """The router's replicas with health and breaker, and each replica's model, version,
        KV size and current admission limits. Replicas are named by URL. A replica that
        cannot be read has `error` and no limits."""
        router, replicas = await fleet.replicas()
        hellos = requests.hellos()
        out = []
        for replica in replicas:
            hello = hellos.get(replica)
            try:
                limits = Limits.model_validate(await fleet.get(f"{replica}/admin/limits"))
            except ToolError as e:
                out.append(ReplicaConfig(replica=replica, error=str(e), limits=None, hello=hello))
                continue
            out.append(ReplicaConfig(replica=replica, limits=limits, hello=hello))
        return Config(url=url, router=router, replicas=out)

    @server.tool(annotations=READ)
    async def bench_summary() -> Run:
        """The committed benchmark run that started last, with its summary.md."""
        run = latest_run(bench_dir)
        if run is None:
            raise ToolError(f"no run with env.json and summary.md under {bench_dir}")
        return run

    @server.tool(annotations=CONTROL)
    async def set_limits(
        replica: str,
        max_num_seqs: Annotated[int, Field(ge=1, le=ev.MAX_OWNERS)] | None = None,
        max_in_flight: Annotated[int, Field(ge=1)] | None = None,
    ) -> Limits:
        """Set one replica's admission limits; `replica` is a URL from `config`. A lower
        max_num_seqs preempts nobody: admission waits until fewer rows run. A lower
        max_in_flight ends nobody: new requests get 503 until open ones fall below it."""
        _, replicas = await fleet.replicas()
        if replica.rstrip("/") not in replicas:
            raise ToolError(f"unknown replica {replica!r}; config lists {replicas}")
        body = {
            k: v
            for k, v in (("max_num_seqs", max_num_seqs), ("max_in_flight", max_in_flight))
            if v is not None
        }
        if not body:
            raise ToolError("set max_num_seqs, max_in_flight or both")
        return Limits.model_validate(await fleet.post(f"{replica.rstrip('/')}/admin/limits", body))

    return server
