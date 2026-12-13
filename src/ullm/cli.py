"""The ``ullm`` command. ``ullm serve`` runs the API server (A1, decision 0011); ``ullm sim`` runs
the real engine on FakeRunner (DEC-3, decision 0010)."""

import argparse
import asyncio
import random
import sys
from collections import Counter
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
import uvicorn

from ullm.core.client import EngineClient, Unavailable
from ullm.core.engine import Delta, EngineConfig, Failed, Finished
from ullm.mcp.server import build, local_url
from ullm.models import DEFAULT_MODEL, MODELS
from ullm.runner.base import Runner, RunnerInfo, SamplingParams, Tokenizer
from ullm.runner.fake_runner import FakeDetokenizer, FakeRunner, FakeTokenizer, Latency
from ullm.server import tracing
from ullm.server.app import DEFAULT_MAX_TOKENS, GRACEFUL_SHUTDOWN_S, ServeConfig, create_app
from ullm.server.grammar import Grammars
from ullm.telemetry import events as ev
from ullm.telemetry import trace
from ullm.telemetry.bus import Bus, Hub, TelemetryClock
from ullm.telemetry.check import check_trace

SIM_INFO = RunnerInfo(
    model_id="fake", vocab_size=1000, eos_token_ids=frozenset({0}), max_model_len=4096
)
SIM_CONFIG = EngineConfig(source="sim")
# A latency model for watching the engine, not a measurement of any machine.
SIM_LATENCY = Latency(
    prefill_base_ms=2.0, prefill_per_token_ms=0.01, decode_base_ms=1.0, decode_per_row_ms=0.2
)


async def _client(engine: EngineClient, rng: random.Random, disconnect: float) -> str:
    """One simulated client; returns how its request ended."""
    await asyncio.sleep(rng.uniform(0, 0.5))
    leaves = rng.random() < disconnect
    prompt = tuple(rng.randrange(1, SIM_INFO.vocab_size) for _ in range(rng.randint(1, 256)))
    sampling = SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=rng.randrange(2**32))
    stop = (f" t{rng.randrange(SIM_INFO.vocab_size)} ",) if rng.random() < 0.2 else ()
    try:
        stream = engine.submit(
            prompt, sampling, max_tokens=64 if leaves else rng.randint(1, 64), stop=stop
        )
    except Unavailable as e:
        return f"refused ({e.why})"
    outcome = "no end"
    async with stream:
        async for out in stream:
            match out:
                case Delta() if leaves:
                    return "left early"
                case Finished(reason=reason):
                    outcome = f"finished ({reason})"
                case Failed(reason=reason):
                    outcome = f"failed ({reason})"
    return outcome


async def _sim(clients: int, seed: int, disconnect: float) -> tuple[list[ev.Frame], Counter[str]]:
    clock, bus = TelemetryClock.start(), Bus()
    hub = Hub(bus, clock, SIM_CONFIG.replica)
    frames_task = asyncio.create_task(_collect(hub.subscribe()))
    hub_task = asyncio.create_task(hub.run())
    engine = EngineClient.start(
        FakeRunner(SIM_INFO, SIM_LATENCY), FakeDetokenizer, SIM_CONFIG, bus.emit, clock
    )
    outcomes = await asyncio.gather(
        *(_client(engine, random.Random(f"{seed}-{i}"), disconnect) for i in range(clients))
    )
    await engine.close()  # the engine thread has exited, so the bus holds every event
    hub.close()
    await hub_task
    return await frames_task, Counter(outcomes)


async def _collect(frames: AsyncIterator[ev.Frame]) -> list[ev.Frame]:
    return [frame async for frame in frames]


def _run_sim(args: argparse.Namespace) -> int:
    frames, outcomes = asyncio.run(_sim(args.clients, args.seed, args.disconnect))
    if args.trace:
        trace.write(args.trace, frames)
    report = check_trace(frames)
    events = sum(len(frame.events) for frame in frames)
    print(f"{args.clients} clients, {report.steps} steps, {events} events")
    for outcome, n in sorted(outcomes.items()):
        print(f"  {n:4d}  {outcome}")
    # A refusal past max_in_flight is the bound working; the trace check covers the rest.
    bad = [o for o in outcomes if not o.startswith(("finished", "left early", "refused (full)"))]
    for problem in report.problems:
        print(f"trace problem: {problem}", file=sys.stderr)
    if bad:
        print(f"clients that did not end well: {bad}", file=sys.stderr)
    if report.ok and not bad:
        print("trace check: ok")
        return 0
    return 1


def _serve(args: argparse.Namespace) -> int:
    runner: Runner
    tokenizer: Tokenizer
    grammars = None  # the fake spells tokens as " t{i}", which is never JSON (0049)
    if args.fake:
        info = SIM_INFO.capped(args.max_model_len)
        runner, tokenizer = FakeRunner(info, SIM_LATENCY), FakeTokenizer()
        served = args.served_model_name or SIM_INFO.model_id
    else:
        from ullm.runner.mlx_runner import load_mlx  # MLX exists only on Apple Silicon

        spec = MODELS[args.model]
        runner, mlx_tokenizer = load_mlx(spec, args.max_model_len)
        info = runner.info()
        grammars = Grammars.from_json(
            mlx_tokenizer.tokenizer_json(), info.vocab_size, info.eos_token_ids
        )
        tokenizer = mlx_tokenizer
        served = args.served_model_name or spec.repo
    config = ServeConfig(
        served_model=served,
        default_max_tokens=args.default_max_tokens,
        engine=EngineConfig(
            max_num_seqs=args.max_num_seqs,
            max_kv_slots=args.max_kv_slots,
            kv_pool_bytes=None if args.kv_pool_gib is None else int(args.kv_pool_gib * 2**30),
            max_in_flight=args.max_in_flight,
            prefix_cache=args.prefix_cache == "on",
        ),
        record=args.record,
    )
    emit = _drop if args.telemetry == "off" else None
    tracers = None
    if args.otlp_endpoint is not None:
        tracers = tracing.provider(
            args.otlp_endpoint, f"127.0.0.1:{args.port}", timeout_s=GRACEFUL_SHUTDOWN_S
        )
    try:
        # Local by default (rule 14): no option binds another address.
        uvicorn.run(
            create_app(
                runner,
                tokenizer,
                config,
                emit,
                grammars,
                tracer=None if tracers is None else tracers.get_tracer("ullm"),
            ),
            host="127.0.0.1",
            port=args.port,
            timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S,
        )
    finally:
        if tracers is not None:
            tracers.shutdown()
    return 0


def _run_mcp(args: argparse.Namespace) -> int:
    async def main() -> None:
        async with httpx2.AsyncClient() as http:
            await build(args.url, args.bench_dir, http).run_stdio_async()

    asyncio.run(main())
    return 0


def _otlp_endpoint(value: str) -> str:
    """A collector's base URL, as the router checks it (decision 0052): the exporter appends
    ``/v1/traces``, and sends nowhere useful for anything else."""
    url = urlsplit(value)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.path.strip("/")
        or "?" in value
        or "#" in value
        or url.username is not None
    ):
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a collector's base URL, such as http://127.0.0.1:4318"
        )
    return value


def _positive(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError(f"{n} is not at least 1")
    return n


def _drop(event: ev.Event) -> None:
    """``--telemetry off``: M1's behaviour, the base for the overhead (decision 0023)."""


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ullm")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the OpenAI-compatible API server")
    serve.add_argument("--model", choices=sorted(MODELS), default=DEFAULT_MODEL.key)
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--served-model-name", help="the model id clients send; default the repo")
    serve.add_argument("--default-max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    serve.add_argument(
        "--max-num-seqs",
        type=int,
        default=EngineConfig().max_num_seqs,
        help="requests in one decode batch",
    )
    serve.add_argument(
        "--max-kv-slots",
        type=int,
        default=EngineConfig().max_kv_slots,
        help="padded KV slots the batch may reserve; at least the model's max_model_len",
    )
    serve.add_argument(
        "--kv-pool-gib",
        type=float,
        help="memory for the KV block pool; default as many tokens as --max-kv-slots",
    )
    serve.add_argument("--max-in-flight", type=int, default=EngineConfig().max_in_flight)
    serve.add_argument(
        "--max-model-len",
        type=_positive,
        help="the longest prompt and reply, in tokens; default the model's. A shorter one "
        "lets --kv-pool-gib go lower",
    )
    serve.add_argument("--fake", action="store_true", help="FakeRunner and FakeTokenizer: no model")
    serve.add_argument("--telemetry", choices=["on", "off"], default="on")
    serve.add_argument(
        "--prefix-cache",
        choices=["on", "off"],
        default="on",
        help="share KV blocks of repeated prompt prefixes; off for comparison runs",
    )
    serve.add_argument("--record", type=Path, help="write the run's telemetry to this .jsonl.gz")
    serve.add_argument(
        "--otlp-endpoint",
        type=_otlp_endpoint,
        help="send traces as OTLP/HTTP to this collector, such as http://127.0.0.1:4318",
    )
    sim = commands.add_parser("sim", help="run the real engine on FakeRunner with fake clients")
    sim.add_argument("--clients", type=int, default=50)
    sim.add_argument("--seed", type=int, default=0)
    sim.add_argument("--disconnect", type=float, default=0.2, help="share that leave early")
    sim.add_argument("--trace", type=Path, help="also write the frames to this .jsonl.gz")
    mcp = commands.add_parser("mcp", help="an MCP server on stdio over a running uLLM (A4)")
    mcp.add_argument(
        "--url", default="http://127.0.0.1:8000", help="the router or one replica, on this machine"
    )
    mcp.add_argument("--bench-dir", type=Path, default=Path("bench/results"))
    args = parser.parse_args(argv)
    if args.command == "serve" and args.record and args.telemetry == "off":
        parser.error("--record needs --telemetry on")
    if args.command == "mcp":
        try:
            args.url = local_url(args.url)
        except ValueError as e:
            parser.error(str(e))
        return _run_mcp(args)
    return _serve(args) if args.command == "serve" else _run_sim(args)


if __name__ == "__main__":
    sys.exit(main())
