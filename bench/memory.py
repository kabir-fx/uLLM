"""KV memory waste from uLLM's per-chunk recordings in a session (decision 0042): E8's waste
in the block pool, the working tensor's padding, and the KV bytes each holds, beside the
server's measured peak footprint.

    uv run python -m bench.memory bench/results/m3/b-c8 bench/results/m3/c-c8   # memory.md
"""

import argparse
import statistics
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from bench.analysis import REGIMES, Session, load_session, load_text
from bench.regimes import ChunkSpan

from ullm.telemetry import events as ev
from ullm.telemetry.trace import iter_frames

MEMORY = "memory.md"
WORKING_STEP = 256  # ullm.runner.kv.batch.STEP: the working tensor grows in these steps
GIB = 2**30


@dataclass(frozen=True)
class DecodeMoment:
    """The working tensor after one decode step: every row padded to the longest."""

    rows: int
    tokens: int
    padded_slots: int


@dataclass(frozen=True)
class PoolMoment:
    """The block pool at one snapshot. ``empty_slots`` is E8's waste: the unwritten slots in
    each row's last block."""

    in_use: int
    cached: int
    empty_slots: int


def _capacity(length: int) -> int:
    """``ullm.runner.kv.batch._capacity``: the next multiple of the step above ``length``."""
    return (length // WORKING_STEP + 1) * WORKING_STEP


def walk(
    events: Iterable[ev.Event], block_size: int
) -> tuple[list[DecodeMoment], list[PoolMoment]]:
    """Each row's KV context from the events, checked against every step's ``kv_tokens``."""
    prompt: dict[str, int] = {}
    sampled: dict[str, int] = {}
    held: dict[str, int] = {}
    batch: frozenset[str] = frozenset()
    capacity = 0
    decodes, pools = [], []
    for e in events:
        match e:
            case ev.ReqArrived():
                prompt[e.rid], sampled[e.rid] = e.prompt_tokens, 0
            case ev.Step(kind="prefill"):
                for rid in e.rids:
                    # A resumed row prefills its prompt and every token sampled before.
                    held[rid] = prompt[rid] + sampled[rid]
                    sampled[rid] += 1
            case ev.Step(kind="decode"):
                # The runner repacks the batch when its rows change, and grows it only
                # when the next token has no slot.
                if frozenset(e.rids) != batch:
                    batch = frozenset(e.rids)
                    capacity = _capacity(max(held[rid] for rid in e.rids))
                for rid in e.rids:
                    held[rid] += 1
                    sampled[rid] += 1
                longest = max(held[rid] for rid in e.rids)
                if longest > capacity:
                    capacity = _capacity(longest)
                decodes.append(
                    DecodeMoment(
                        len(e.rids), sum(held[rid] for rid in e.rids), len(e.rids) * capacity
                    )
                )
            case ev.ReqFinished() | ev.ReqAborted() | ev.ReqPreempted():
                held.pop(e.rid, None)
            case ev.KvSnapshot():
                states = e.block_states()
                cached = states.count(ev.BLOCK_CACHED)
                in_use = len(states) - cached - states.count(ev.BLOCK_FREE)
                empty = sum(-n % block_size for n in held.values())
                pools.append(PoolMoment(in_use, cached, empty))
        if isinstance(e, ev.Step) and sum(held.values()) != e.kv_tokens:
            raise ValueError(
                f"step {e.n}: the rows hold {sum(held.values())} tokens, kv_tokens says "
                f"{e.kv_tokens}"
            )
    return decodes, pools


@dataclass(frozen=True)
class ChunkMemory:
    waste: list[float]  # E8 waste ratio at each snapshot with blocks in use
    padding: list[float]  # the working tensor's share of padded slots, each decode step
    store_slots: int  # the most slots In use and Cached blocks held at once
    working_slots: int  # the most slots the working tensor held at once
    cached_tokens: int  # prompt tokens the prefix cache served, requests admitted in the span
    prompt_tokens: int  # their prompt tokens
    max_rows: int  # the most rows in one decode step


def chunk_memory(path: Path, span: ChunkSpan) -> ChunkMemory:
    """One chunk's recording, the whole server life walked, figures kept inside the span."""
    events = [e for f in iter_frames(path) for e in f.events]
    hello = next(e for e in events if isinstance(e, ev.Hello))
    block = hello.kv.block_size
    if block is None:
        raise ValueError(f"{path}: hello names no block size")
    start = span.start_unix * 1000 - hello.epoch_unix_ms
    end = span.end_unix * 1000 - hello.epoch_unix_ms
    inside = [e for e in events if start <= e.t <= end]
    decodes, pools = walk(events, block)
    kept = {id(e) for e in inside}
    decode_events = [e for e in events if isinstance(e, ev.Step) and e.kind == "decode"]
    snapshot_events = [e for e in events if isinstance(e, ev.KvSnapshot)]
    d = [m for m, e in zip(decodes, decode_events, strict=True) if id(e) in kept]
    p = [m for m, e in zip(pools, snapshot_events, strict=True) if id(e) in kept]
    prompts = {e.rid: e.prompt_tokens for e in events if isinstance(e, ev.ReqArrived)}
    admitted = [e for e in inside if isinstance(e, ev.ReqAdmitted)]
    return ChunkMemory(
        waste=[m.empty_slots / (m.in_use * block) for m in p if m.in_use],
        padding=[1 - m.tokens / m.padded_slots for m in d],
        store_slots=max(((m.in_use + m.cached) * block for m in p), default=0),
        working_slots=max((m.padded_slots for m in d), default=0),
        cached_tokens=sum(e.cached_tokens for e in admitted),
        prompt_tokens=sum(prompts[e.rid] for e in admitted),
        max_rows=max((m.rows for m in d), default=0),
    )


def _p50_max(values: Sequence[float]) -> str:
    if not values:
        return "n/a"
    return f"{statistics.median(values):.2%}, {max(values):.2%}"


def _gib(slots: Sequence[int], bytes_per_token: int) -> str:
    if not slots:
        return "n/a"
    return f"{max(slots) * bytes_per_token / GIB:.2f}"


def report(session: Session, bytes_per_token: int) -> str:
    g = session.group
    lines = [
        f"# KV memory: {g.name}, {load_text(g)}, {session.verdict}",
        "",
        "From each uLLM chunk's recording, inside the client's measured span. E8 waste is the "
        "unwritten slots in each row's last block over the slots of the blocks in use, at "
        "each `kv.snapshot`. Padding is the working tensor's share of slots no token fills, "
        f"at each decode step: every row is padded to the longest, rounded up to "
        f"{WORKING_STEP}. Store and working tensor are the most KV each held at once, at "
        f"{bytes_per_token:,} bytes per token; both come from the engine's state, not from "
        "a memory reading. The peak footprint is measured: `phys_footprint_peak` after each "
        "chunk, weights and everything else included. The prefix hit rate is the prompt "
        "tokens the cache served over all prompt tokens, for requests admitted in the span; "
        "max rows is the most rows in one decode step. One row per regime: Transition blocks "
        "are in no row (decision 0016).",
        "",
        "| Engine | Regime | Blocks | E8 waste p50, max | Padding p50, max | Store GiB | "
        "Working tensor GiB | Peak footprint GiB, max | Prefix hit rate | Max rows |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for spec in g.servers_in_order:
        for regime in REGIMES:
            blocks = {b for b, r in session.regimes.items() if r is regime}
            chunks = [
                chunk_memory(session.path / f"{spec.name}-{b}.jsonl.gz", span)
                for (b, name), span in sorted(session.spans.items())
                if name == spec.name
                and b in blocks
                and (session.path / f"{spec.name}-{b}.jsonl.gz").exists()
            ]
            if not chunks:
                continue
            peaks = [
                p.peak_bytes
                for p in session.probes
                if p.engine == spec.name and p.block in blocks and p.peak_bytes
            ]
            peak = f"{max(peaks) / GIB:.2f}" if peaks else "n/a"
            prompt = sum(c.prompt_tokens for c in chunks)
            hits = f"{sum(c.cached_tokens for c in chunks) / prompt:.2%}" if prompt else "n/a"
            lines.append(
                f"| {spec.name} | {regime.value} | {len(chunks)} "
                f"| {_p50_max([w for c in chunks for w in c.waste])} "
                f"| {_p50_max([x for c in chunks for x in c.padding])} "
                f"| {_gib([c.store_slots for c in chunks], bytes_per_token)} "
                f"| {_gib([c.working_slots for c in chunks], bytes_per_token)} | {peak} | {hits} "
                f"| {max(c.max_rows for c in chunks)} |"
            )
    return "\n".join([*lines, ""])


def bytes_per_token(model: str) -> int:
    from ullm.models import MODELS
    from ullm.runner.mlx_runner import load_mlx  # MLX exists only on Apple Silicon

    runner, _ = load_mlx(MODELS[model])
    per_token = runner.info().kv_bytes_per_token
    if per_token is None:
        raise ValueError("the runner reports no KV bytes per token")
    return per_token


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.memory")
    parser.add_argument("dirs", nargs="+", type=Path, help="session directories")
    args = parser.parse_args(argv)
    per_token: dict[str, int] = {}
    for path in args.dirs:
        session = load_session(path)
        model = session.group.model
        if model not in per_token:
            per_token[model] = bytes_per_token(model)
        (path / MEMORY).write_text(report(session, per_token[model]))
        print(f"wrote {path / MEMORY}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
