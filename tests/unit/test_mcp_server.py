"""Decision 0052 items 1 and 4: the MCP server stays on this machine and finds the newest run."""

import json
from pathlib import Path

import pytest

from ullm.mcp.server import latest_run, local_url


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8000", "http://localhost:8001/", "http://localhost:8002"]
)
def test_a_loopback_url_is_taken_without_a_trailing_slash(url: str) -> None:
    assert local_url(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.2:8000",
        "http://example.com:8000",
        "https://127.0.0.1:8000",
        "http://127.0.0.1",
        "http://127.0.0.1:8000/v1",
        "http://user@127.0.0.1:8000",
        "127.0.0.1:8000",
    ],
)
def test_any_other_url_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match=r"must be http://127\.0\.0\.1:<port>"):
        local_url(url)


def _run(root: Path, name: str, started: str | None, summary: bool = True) -> None:
    run = root / name
    run.mkdir(parents=True)
    if started is not None:
        (run / "env.json").write_text(json.dumps({"started": started, "commit": f"c-{name}"}))
    if summary:
        (run / "summary.md").write_text(f"# {name}\n")


def test_the_newest_run_by_start_time_wins_whatever_its_path(tmp_path: Path) -> None:
    _run(tmp_path, "m9/z-old", "2026-11-01T00:00:00+00:00")
    _run(tmp_path, "m1/a-new", "2026-11-20T10:00:00+00:00")
    _run(tmp_path, "m5/no-summary", "2026-12-01T00:00:00+00:00", summary=False)
    _run(tmp_path, "m5/no-env", None)
    run = latest_run(tmp_path)
    assert run is not None
    assert (run.path, run.started, run.commit, run.summary) == (
        "m1/a-new",
        "2026-11-20T10:00:00+00:00",
        "c-m1/a-new",
        "# m1/a-new\n",
    )


def test_no_committed_run_gives_none(tmp_path: Path) -> None:
    assert latest_run(tmp_path) is None
    assert latest_run(tmp_path / "missing") is None
