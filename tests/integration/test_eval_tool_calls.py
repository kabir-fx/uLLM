"""Q6: the tool-call part starts a server, asks it every item with its tools one at a time, and
stops it (decision 0045). ``ullm serve --fake`` stands in for the model, so no reply holds a
call; the plumbing is what this checks."""

import socket
import sys
from pathlib import Path

from evals import data
from evals.tool_calls import run


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_every_item_gets_one_scored_reply_from_a_server_the_run_stops(tmp_path: Path) -> None:
    every = data.bfcl()
    items = [*every[:3], *every[400:402]]
    port = _free_port()
    log = tmp_path / "server.log"

    summary, results = run(
        f"{sys.executable} -m ullm.cli serve --fake --port {port}", port, items, log
    )

    assert [r.id for r in results] == [i.id for i in items]
    assert all(r.completion_tokens > 0 for r in results)
    assert summary.items == 5
    assert sum(summary.outcomes.values()) == 5
    assert summary.output_tokens == sum(r.completion_tokens for r in results)
    assert summary.wall_s > 0
    assert log.stat().st_size > 0
    with socket.socket() as s:
        assert s.connect_ex(("127.0.0.1", port)) != 0, "the server still listens"
