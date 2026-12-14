"""The M7-T1 matrix, a few sessions at a sitting (decision 0055).

uv run python -m bench.m7 run --dir ~/ullm-m7-run a-c8 d
uv run python -m bench.m7 complete --dir ~/ullm-m7-run
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from bench import schema

A = "bench/workloads/a.json"
B = "bench/workloads/b-session.json"
C = "bench/workloads/c.json"
D = "bench/workloads/d.json"


A_CLOSED = "workload A, closed loop"
A_OPEN = "workload A, open loop"
BCD = "workloads B to D"


@dataclass(frozen=True)
class Run:
    workload: str
    table: str
    """The sessions one report reads; each table runs from one commit (decision 0055)."""
    settle: int = 600
    blocks: int | None = None
    attempt: bool = False
    """An attempt may fail on a 16 GB Mac and write no summary.md (decision 0055, finding 7)."""


RUNS: dict[str, Run] = {
    **{f"a-{load}": Run(A, A_CLOSED) for load in ("c1", "c2", "c4", "c8", "c16")},
    **{f"a-r{i}": Run(A, A_OPEN) for i in range(1, 6)},
    "b-c8": Run(B, BCD),
    "c-c8": Run(C, BCD),
    "d": Run(D, BCD),
    "b-c8-mlx-cache": Run(B, BCD, settle=0, blocks=1, attempt=True),
    "c-c8-mlx": Run(C, BCD, settle=0, attempt=True),
    "d-mlx": Run(D, BCD, settle=0, blocks=1, attempt=True),
}

Launch = Callable[[Sequence[str]], int]


def argv(name: str, out: Path) -> list[str]:
    spec = RUNS[name]
    blocks = [] if spec.blocks is None else ["--blocks", str(spec.blocks)]
    return [
        *("uv", "run", "--locked", "python", "-m", "bench.session"),
        f"bench/groups/m7-{name}.json",
        *("--workload", spec.workload, "--settle", str(spec.settle), *blocks),
        *("--out", str(out)),
    ]


def _commit(session: Path) -> str:
    commit: str = json.loads((session / schema.ENV).read_text())["commit"]
    return commit


def _ran(run_dir: Path) -> dict[str, str]:
    """Each session in the run directory, by name, with the commit it ran at."""
    return {
        name: _commit(run_dir / name) for name in RUNS if (run_dir / name / schema.ENV).exists()
    }


def refusals(names: Sequence[str], run_dir: Path, *, head: str, dirty: bool) -> list[str]:
    found = []
    if dirty:
        found.append("the tree has uncommitted changes: the matrix runs from one clean commit")
    for name in sorted({n for n in names if names.count(n) > 1}):
        found.append(f"{name} is named twice")
    for name in dict.fromkeys(names):
        if (run_dir / name).exists():
            found.append(f"{run_dir / name} exists: move it aside to run {name} again")
    tables = {RUNS[n].table for n in names}
    for name, commit in _ran(run_dir).items():
        if RUNS[name].table in tables and commit != head:
            found.append(
                f"{name} ran at {commit[:7]}, HEAD is {head[:7]}: "
                f"every session of {RUNS[name].table} runs from one commit"
            )
    return found


def run(names: Sequence[str], run_dir: Path, *, head: str, dirty: bool, launch: Launch) -> int:
    """Run the named sessions in order. 2 when the sitting is refused or a session refuses
    to start; 1 when a judged session writes no summary.md, and the rest do not run."""
    found = refusals(names, run_dir, head=head, dirty=dirty)
    if found:
        print("refusing to start:", *(f"  - {p}" for p in found), sep="\n", file=sys.stderr)
        return 2
    for i, name in enumerate(names):
        print(f"{datetime.now():%H:%M} session {i + 1} of {len(names)}: {name}", flush=True)
        launch(argv(name, run_dir / name))
        left = ", ".join(names[i + 1 :]) or "none"
        if not (run_dir / name).exists():
            print(f"{name} refused to start; not run: {left}", file=sys.stderr)
            return 2
        if not (run_dir / name / schema.SUMMARY).exists():
            if RUNS[name].attempt:
                print(f"{name} failed, as an attempt may on a 16 GB Mac (decision 0055)")
                continue
            print(f"{name} wrote no summary.md; not run: {left}", file=sys.stderr)
            return 1
    print(f"{datetime.now():%H:%M} done: {', '.join(names)}")
    return 0


def incomplete(run_dir: Path) -> list[str]:
    """What keeps the run directory from being the whole matrix."""
    found = []
    for name, spec in RUNS.items():
        if not (run_dir / name).exists():
            found.append(f"{name} has not run")
        elif not spec.attempt and not (run_dir / name / schema.SUMMARY).exists():
            found.append(f"{name} has no summary.md: move it aside and run it again")
    commits: dict[str, set[str]] = {}
    for name, commit in _ran(run_dir).items():
        commits.setdefault(RUNS[name].table, set()).add(commit)
    for table, ran in commits.items():
        if len(ran) > 1:
            found.append(f"{table} ran at {len(ran)} commits: {sorted(c[:7] for c in ran)}")
    return found


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def main(args: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bench.m7")
    commands = parser.add_subparsers(dest="command", required=True)
    sitting = commands.add_parser("run", help="run the named sessions, in order")
    sitting.add_argument("--dir", type=Path, required=True, help="the run directory")
    sitting.add_argument("names", nargs="+", choices=list(RUNS))
    check = commands.add_parser("complete", help="exit 1 until every session has run")
    check.add_argument("--dir", type=Path, required=True, help="the run directory")
    parsed = parser.parse_args(args)
    if parsed.command == "complete":
        found = incomplete(parsed.dir)
        print(*found, sep="\n", file=sys.stderr)
        return 1 if found else 0
    if shutil.which("caffeinate"):
        # Each session holds the Mac awake; this holds it between them too.
        subprocess.Popen(["caffeinate", "-ims", "-w", str(os.getpid())])
    return run(
        parsed.names,
        parsed.dir,
        head=_git("rev-parse", "HEAD").strip(),
        dirty=bool(_git("status", "--porcelain").strip()),
        launch=lambda a: subprocess.run(a).returncode,
    )


if __name__ == "__main__":
    sys.exit(main())
