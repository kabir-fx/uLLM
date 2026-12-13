"""The routing benchmark's table (decision 0054): for each policy, the share of prompt tokens
from the replicas' prefix caches, and TTFT.

    uv run python -m bench.routing bench/results/m5/b bench/results/m5/b-multi   # routing.md
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from bench.analysis import REGIMES, Session, load_session
from bench.turns import row

ROUTING = "routing.md"


def _cell(value: float | None, form: str) -> str:
    return "n/a" if value is None else format(value, form)


def report(session: Session) -> str:
    g = session.group
    lines = [
        f"# Routing: {g.name}, {session.verdict}",
        "",
        "Each engine is the router in front of two `ullm serve` replicas, with the policy its "
        "name gives. The replicas share one GPU, so routing adds no throughput here: no "
        "throughput claim. From the cache is the share of prompt tokens that the replicas "
        "reported as cached. Each chunk starts a new stack, so every chunk starts with cold "
        "caches. Each row pools a regime's blocks; times in ms.",
    ]
    for regime in REGIMES:
        blocks = [b for b, r in session.regimes.items() if r == regime]
        if not blocks:
            continue
        lines += [
            "",
            f"## {regime.value}, {len(blocks)} blocks",
            "",
            "| Engine | Requests | Failed | Prompt tokens, mean | From the cache "
            "| TTFT p50 | TTFT p99 |",
            "|---|---|---|---|---|---|---|",
        ]
        for spec in g.servers_in_order:
            r = row("all", [rec.sent for rec in session.measured(spec.name, blocks)])
            lines.append(
                f"| {spec.name} | {r.requests} | {r.failed} | {_cell(r.prompt_mean, ',.0f')} "
                f"| {_cell(r.cached_share, '.1%')} | {_cell(r.ttft_p50, '.0f')} "
                f"| {_cell(r.ttft_p99, '.0f')} |"
            )
    return "\n".join([*lines, ""])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.routing")
    parser.add_argument("dirs", nargs="+", type=Path, help="session directories")
    args = parser.parse_args(argv)
    for path in args.dirs:
        (path / ROUTING).write_text(report(load_session(path)))
        print(f"wrote {path / ROUTING}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
