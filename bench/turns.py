"""Workload D per turn, from a recorded-pace session (decision 0051): how much of each turn's
prompt came from the prefix cache, and its TTFT.

    uv run python -m bench.turns bench/results/m6/d      # writes turns.md
"""

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from bench import schema
from bench.analysis import REGIMES, Session, load_session, nearest_rank, per_request
from bench.schema import Sent, TraceWorkload

TURNS = "turns.md"
# (label, first turn, last turn or None for no end)
BUCKETS: tuple[tuple[str, int, int | None], ...] = (
    ("1", 1, 1),
    ("2-4", 2, 4),
    ("5-9", 5, 9),
    ("10-19", 10, 19),
    ("20+", 20, None),
)


@dataclass(frozen=True)
class TurnRow:
    turns: str
    requests: int
    failed: int
    prompt_mean: float | None
    cached_share: float | None  # None: the target did not report cached tokens
    ttft_p50: float | None
    ttft_p99: float | None
    timed: int  # replies whose first output was text


def row(label: str, sent: Sequence[Sent]) -> TurnRow:
    """One row of figures over the replies in ``sent``."""
    ok = [s for s in sent if s.error is None and s.usage is not None]
    usages = [s.usage for s in ok if s.usage is not None]
    prompt = sum(u.prompt_tokens for u in usages)
    cached = [u.cached_tokens for u in usages]
    share = None if not usages or None in cached else sum(c or 0 for c in cached) / prompt
    ttfts = sorted(t for s in ok if (t := per_request("TTFT", s)) is not None)
    return TurnRow(
        turns=label,
        requests=len(sent),
        failed=len(sent) - len(ok),
        prompt_mean=prompt / len(usages) if usages else None,
        cached_share=share,
        ttft_p50=nearest_rank(ttfts, 50) if ttfts else None,
        ttft_p99=nearest_rank(ttfts, 99) if ttfts else None,
        timed=len(ttfts),
    )


def per_turn(sent: Sequence[Sent], turns: Mapping[str, int]) -> list[TurnRow]:
    """A row per bucket that holds a reply, then one for every turn."""
    rows = []
    for label, lo, hi in BUCKETS:
        inside = [s for s in sent if lo <= turns[s.id] and (hi is None or turns[s.id] <= hi)]
        if inside:
            rows.append(row(label, inside))
    return [*rows, row("all", sent)]


def _cell(value: float | None, form: str) -> str:
    return "n/a" if value is None else format(value, form)


def report(session: Session, workload: TraceWorkload) -> str:
    g = session.group
    turns = {r.id: r.turn for r in workload.requests}
    sessions = len({r.session for r in workload.requests})
    lines = [
        f"# Workload D per turn: {g.name}, {session.verdict}",
        "",
        f"{len(workload.requests)} requests in {sessions} agent sessions, recorded with "
        f"{workload.capture.agent} on {workload.capture.model}, replayed at their recorded "
        "offsets. The history holds the capture model's replies, not the replayed model's, so "
        "a turn's cache can hold the turn before's prompt but not its reply: the share from "
        "the cache is a lower bound on a live agent's. TTFT is the first text chunk; a reply "
        "that opens with a tool call shows no first token to the client and is counted but "
        "not timed. Each row pools a regime's blocks; times in ms.",
    ]
    for regime in REGIMES:
        blocks = [b for b, r in session.regimes.items() if r == regime]
        if not blocks:
            continue
        lines += [
            "",
            f"## {regime.value}, {len(blocks)} blocks",
            "",
            "| Turns | Engine | Requests | Failed | Prompt tokens, mean | From the cache "
            "| TTFT p50 | TTFT p99 | Timed |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for spec in g.servers_in_order:
            sent = [r.sent for r in session.measured(spec.name, blocks)]
            for row in per_turn(sent, turns):
                lines.append(
                    f"| {row.turns} | {spec.name} | {row.requests} | {row.failed} "
                    f"| {_cell(row.prompt_mean, ',.0f')} | {_cell(row.cached_share, '.1%')} "
                    f"| {_cell(row.ttft_p50, '.0f')} | {_cell(row.ttft_p99, '.0f')} "
                    f"| {row.timed} |"
                )
    return "\n".join([*lines, ""])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.turns")
    parser.add_argument("dirs", nargs="+", type=Path, help="recorded-pace session directories")
    args = parser.parse_args(argv)
    for path in args.dirs:
        plan = json.loads((path / schema.PLAN).read_text())
        workload = schema.load_any(Path(plan["workload"]))
        if not isinstance(workload, TraceWorkload):
            print(f"{path}: {plan['workload']} is not a trace workload", file=sys.stderr)
            return 2
        (path / TURNS).write_text(report(load_session(path), workload))
        print(f"wrote {path / TURNS}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
