"""Workload C's prefill stall, from an in-order session (decision 0042): how long the rows
that decode while the long prompt waits for its first token go without a chunk.

    uv run python -m bench.stall bench/results/m3/c-c8      # writes stall.md
"""

import argparse
import statistics
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from bench.analysis import REGIMES, Session, load_session
from bench.schema import Sent

from ullm.telemetry import events as ev
from ullm.telemetry.trace import iter_frames

STALL = "stall.md"


@dataclass(frozen=True)
class Stall:
    """One chunk's stall. A decoder is a row with a gap between two chunks that overlaps the
    long prompt's wait, from its send to its first chunk."""

    long_ttft_ms: float
    decoders: int
    longest_gap_ms: float | None  # the longest of those gaps
    usual_gap_ms: float | None  # the decoders' median gap outside the wait


def _gaps(s: Sent) -> list[tuple[float, float]]:
    at = [s.sent_unix * 1000 + c for c in s.chunk_ms]
    return list(pairwise(at))


def stall(sent: Sequence[Sent], long_id: str) -> Stall:
    [long] = [s for s in sent if s.id == long_id]
    if not long.chunk_ms:
        raise ValueError(f"{long_id} streamed no chunk")
    start = long.sent_unix * 1000
    end = start + long.chunk_ms[0]
    inside, outside = [], []
    for s in sent:
        if s.id == long_id:
            continue
        gaps = _gaps(s)
        over = [b - a for a, b in gaps if a < end and b > start]
        if over:
            inside.append(max(over))
            outside += [b - a for a, b in gaps if not (a < end and b > start)]
    return Stall(
        long_ttft_ms=long.chunk_ms[0],
        decoders=len(inside),
        longest_gap_ms=max(inside) if inside else None,
        usual_gap_ms=statistics.median(outside) if outside else None,
    )


def long_prefill(path: Path, start_unix: float, end_unix: float) -> ev.Step | None:
    """The prefill step with the most tokens inside a measured span of one recording."""
    events = [e for f in iter_frames(path) for e in f.events]
    hello = next(e for e in events if isinstance(e, ev.Hello))
    start = start_unix * 1000 - hello.epoch_unix_ms
    end = end_unix * 1000 - hello.epoch_unix_ms
    prefills = [
        e
        for e in events
        if isinstance(e, ev.Step) and e.kind == "prefill" and e.t - e.ms >= start and e.t <= end
    ]
    return max(prefills, key=lambda s: s.tokens, default=None)


def _spread(values: Sequence[float | None]) -> str:
    known = [v for v in values if v is not None]
    if not known:
        return "n/a"
    return f"{statistics.median(known):.0f} [{min(known):.0f}, {max(known):.0f}]"


def report(session: Session) -> str:
    g = session.group
    measured = [r for r in session.records if r.phase == "measure"]
    blocks = sorted({r.block for r in measured})
    long_id = max({r.sent.id for r in measured}, key=lambda rid: session.prompt_tokens[rid])
    lines = [
        f"# Prefill stall: {g.name}, concurrency {g.concurrency}, {session.verdict}",
        "",
        f"The long prompt is `{long_id}`, {session.prompt_tokens[long_id]:,} prompt tokens. "
        "A decoder is a row with a gap between two stream chunks that overlaps the long "
        "prompt's wait, from its send to its first chunk. Its stall is the longest such gap. "
        "The usual gap is the decoders' median gap outside the wait. Chunks, not tokens: "
        "the detokenizer can hold a token back. Each cell is the median over a regime's blocks "
        "[lowest, highest]; times in ms. Transition blocks are in no summary row.",
        "",
        "| Engine | Regime | Blocks | Long prompt TTFT | Decoders | Longest decoder gap "
        "| Usual gap | Long prefill step |",
        "|---|---|---|---|---|---|---|---|",
    ]
    per_block = [
        "| Block | Regime | Engine | Long prompt TTFT | Decoders | Longest gap "
        "| Usual gap | Long prefill step |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for spec in g.servers_in_order:
        by_regime: dict[str, list[tuple[Stall, ev.Step | None]]] = {}
        for b in blocks:
            sent = [r.sent for r in session.measured(spec.name, [b])]
            if not sent:
                continue
            regime = session.regimes[b].value if b in session.regimes else "n/a"
            if failed := sum(x.error is not None for x in sent):
                per_block.append(
                    f"| {b} | {regime} | {spec.name} | {failed} of {len(sent)} requests failed "
                    "| | | | |"
                )
                continue
            s = stall(sent, long_id)
            recording = session.path / f"{spec.name}-{b}.jsonl.gz"
            span = session.spans[b, spec.name]
            step = (
                long_prefill(recording, span.start_unix, span.end_unix)
                if recording.exists()
                else None
            )
            by_regime.setdefault(regime, []).append((s, step))
            step_cell = "n/a" if step is None else f"{step.ms:.0f}"
            per_block.append(
                f"| {b} | {regime} | {spec.name} | {s.long_ttft_ms:.0f} | {s.decoders} "
                f"| {_spread([s.longest_gap_ms])} | {_spread([s.usual_gap_ms])} | {step_cell} |"
            )
        for regime in (r.value for r in REGIMES):
            rows = by_regime.get(regime, [])
            if not rows:
                continue
            stalls = [s for s, _ in rows]
            lines.append(
                f"| {spec.name} | {regime} | {len(rows)} "
                f"| {_spread([s.long_ttft_ms for s in stalls])} "
                f"| {_spread([float(s.decoders) for s in stalls])} "
                f"| {_spread([s.longest_gap_ms for s in stalls])} "
                f"| {_spread([s.usual_gap_ms for s in stalls])} "
                f"| {_spread([None if p is None else p.ms for _, p in rows])} |"
            )
    return "\n".join([*lines, "", "## Each block", "", *per_block, ""])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.stall")
    parser.add_argument("dirs", nargs="+", type=Path, help="in-order session directories")
    args = parser.parse_args(argv)
    for path in args.dirs:
        (path / STALL).write_text(report(load_session(path)))
        print(f"wrote {path / STALL}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
