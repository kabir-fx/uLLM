"""Decision 0055: the M7 matrix runs a few sessions at a sitting, every session of one table
from one clean commit, and the report waits for all of them."""

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from bench import m7
from bench.m7 import RUNS, incomplete, refusals, run

HEAD = "a" * 40
OTHER = "b" * 40


def _session(run_dir: Path, name: str, *, commit: str = HEAD, summary: bool = True) -> None:
    out = run_dir / name
    out.mkdir(parents=True)
    (out / "env.json").write_text(json.dumps({"commit": commit}))
    if summary:
        (out / "summary.md").write_text("VALID\n")


class Sessions:
    """Stands in for bench.session: records each argv, writes what the session would."""

    def __init__(
        self, run_dir: Path, *, no_summary: Sequence[str] = (), refused: Sequence[str] = ()
    ) -> None:
        self.run_dir, self.no_summary, self.refused = run_dir, no_summary, refused
        self.ran: list[str] = []

    def __call__(self, argv: Sequence[str]) -> int:
        name = Path(argv[argv.index("--out") + 1]).name
        self.ran.append(name)
        if name in self.refused:
            return 2
        _session(self.run_dir, name, summary=name not in self.no_summary)
        return 1 if name in self.no_summary else 0


def test_every_group_file_has_a_run() -> None:
    groups = {p.stem.removeprefix("m7-") for p in Path("bench/groups").glob("m7-*.json")}
    assert set(RUNS) == groups


def test_a_session_runs_its_group_with_its_workload_settle_and_blocks(tmp_path: Path) -> None:
    assert m7.argv("d-mlx", tmp_path / "d-mlx")[-9:] == [
        "bench/groups/m7-d-mlx.json",
        "--workload",
        "bench/workloads/d.json",
        "--settle",
        "0",
        "--blocks",
        "1",
        "--out",
        str(tmp_path / "d-mlx"),
    ]
    assert "--blocks" not in m7.argv("a-c8", tmp_path / "a-c8")


def test_a_clean_tree_with_new_names_may_run(tmp_path: Path) -> None:
    _session(tmp_path, "a-c1")
    assert refusals(["a-c8", "d"], tmp_path, head=HEAD, dirty=False) == []


def test_a_session_that_exists_is_refused(tmp_path: Path) -> None:
    _session(tmp_path, "a-c8", summary=False)
    [problem] = refusals(["a-c8"], tmp_path, head=HEAD, dirty=False)
    assert "a-c8 exists" in problem


def test_a_name_twice_is_refused(tmp_path: Path) -> None:
    [problem] = refusals(["d", "d"], tmp_path, head=HEAD, dirty=False)
    assert "twice" in problem


def test_a_dirty_tree_is_refused(tmp_path: Path) -> None:
    [problem] = refusals(["d"], tmp_path, head=HEAD, dirty=True)
    assert "uncommitted" in problem


def test_a_session_of_the_same_table_from_another_commit_is_refused(tmp_path: Path) -> None:
    _session(tmp_path, "a-r1", commit=OTHER)
    [problem] = refusals(["a-r2"], tmp_path, head=HEAD, dirty=False)
    assert "a-r1 ran at bbbbbbb" in problem
    assert "HEAD is aaaaaaa" in problem


def test_a_session_of_another_table_may_have_run_at_another_commit(tmp_path: Path) -> None:
    _session(tmp_path, "a-c1", commit=OTHER)
    _session(tmp_path, "a-c16", commit=OTHER)
    assert refusals(["a-r1", "b-c8", "d"], tmp_path, head=HEAD, dirty=False) == []


def test_each_table_is_the_sessions_one_report_reads() -> None:
    tables: dict[str, set[str]] = {}
    for name, spec in RUNS.items():
        tables.setdefault(spec.table, set()).add(name)
    assert sorted(map(sorted, tables.values())) == [
        ["a-c1", "a-c16", "a-c2", "a-c4", "a-c8"],
        ["a-r1", "a-r2", "a-r3", "a-r4", "a-r5"],
        ["b-c8", "b-c8-mlx-cache", "c-c8", "c-c8-mlx", "d", "d-mlx"],
    ]


def test_a_refused_sitting_runs_nothing(tmp_path: Path) -> None:
    sessions = Sessions(tmp_path)
    assert run(["a-c8", "d"], tmp_path, head=HEAD, dirty=True, launch=sessions) == 2
    assert sessions.ran == []


def test_sessions_run_in_the_order_given(tmp_path: Path) -> None:
    sessions = Sessions(tmp_path)
    assert run(["d", "a-c8"], tmp_path, head=HEAD, dirty=False, launch=sessions) == 0
    assert sessions.ran == ["d", "a-c8"]


def test_a_judged_session_without_a_summary_stops_the_sitting(tmp_path: Path) -> None:
    sessions = Sessions(tmp_path, no_summary=["a-c8"])
    assert run(["a-c8", "d"], tmp_path, head=HEAD, dirty=False, launch=sessions) == 1
    assert sessions.ran == ["a-c8"]


def test_an_attempt_without_a_summary_does_not(tmp_path: Path) -> None:
    sessions = Sessions(tmp_path, no_summary=["d-mlx"])
    assert run(["d-mlx", "d"], tmp_path, head=HEAD, dirty=False, launch=sessions) == 0
    assert sessions.ran == ["d-mlx", "d"]


def test_a_session_refused_at_its_start_stops_the_sitting(tmp_path: Path) -> None:
    sessions = Sessions(tmp_path, refused=["c-c8-mlx"])
    assert run(["c-c8-mlx", "d"], tmp_path, head=HEAD, dirty=False, launch=sessions) == 2
    assert sessions.ran == ["c-c8-mlx"]


def _matrix(run_dir: Path) -> None:
    for name, spec in RUNS.items():
        _session(run_dir, name, summary=not spec.attempt)


def test_the_whole_matrix_is_complete(tmp_path: Path) -> None:
    _matrix(tmp_path)
    assert incomplete(tmp_path) == []


def test_a_session_not_run_leaves_it_incomplete(tmp_path: Path) -> None:
    _matrix(tmp_path)
    (tmp_path / "a-r3" / "summary.md").unlink()
    (tmp_path / "a-r3" / "env.json").unlink()
    (tmp_path / "a-r3").rmdir()
    assert incomplete(tmp_path) == ["a-r3 has not run"]


def test_a_judged_session_without_a_summary_leaves_it_incomplete(tmp_path: Path) -> None:
    _matrix(tmp_path)
    (tmp_path / "b-c8" / "summary.md").unlink()
    [problem] = incomplete(tmp_path)
    assert "b-c8 has no summary.md" in problem


def test_two_commits_in_one_table_leave_it_incomplete(tmp_path: Path) -> None:
    _matrix(tmp_path)
    (tmp_path / "d" / "env.json").write_text(json.dumps({"commit": OTHER}))
    [problem] = incomplete(tmp_path)
    assert "aaaaaaa" in problem
    assert "bbbbbbb" in problem


def test_one_commit_per_table_is_complete(tmp_path: Path) -> None:
    _matrix(tmp_path)
    for name in ("a-c1", "a-c2", "a-c4", "a-c8", "a-c16"):
        (tmp_path / name / "env.json").write_text(json.dumps({"commit": OTHER}))
    assert incomplete(tmp_path) == []


def test_main_refuses_a_name_outside_the_matrix(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as e:
        m7.main(["run", "--dir", str(tmp_path), "a-c32"])
    assert e.value.code == 2
    assert not any(tmp_path.iterdir())
