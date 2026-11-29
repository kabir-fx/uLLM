"""Q7: the CI eval gate's items, its threshold, and when it refuses a baseline (decision 0043)."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest
from evals import exact_match, gate
from evals.data import Item
from evals.gate import BASELINE_MODEL, ITEMS, MARGIN, main, setup
from evals.schema import ExactMatch, GateResult, ItemResult

M4_T2_BF16 = Path(gate.__file__).parent / "results/m4/t2-qwen3-0.6b-bf16/items.jsonl"


def test_the_items_are_the_first_20_that_bf16_solved_in_m4_t2() -> None:
    rows = [json.loads(line) for line in M4_T2_BF16.read_text().splitlines()]
    assert tuple(r["index"] for r in rows if r["correct"])[:20] == ITEMS


def _results(items: Sequence[Item], correct: int) -> list[ItemResult]:
    return [
        ItemResult(
            index=item.index,
            gold=str(item.gold),
            answer=str(item.gold) if n < correct else None,
            correct=n < correct,
            finish_reason="stop",
            completion_tokens=7,
            reply="",
        )
        for n, item in enumerate(items)
    ]


def _baseline(path: Path, correct: int, **change: object) -> Path:
    results = _results([Item(i, "", Decimal(0)) for i in ITEMS], correct)
    record = GateResult(
        setup=setup(BASELINE_MODEL).model_copy(update=change),
        exact_match=ExactMatch.of(results, 1.0, None),
    )
    path.write_text(record.model_dump_json())
    return path


@dataclass
class Server:
    correct: int = len(ITEMS)
    launch: str | None = None
    items: list[int] | None = None


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> Server:
    """Replaces the server with one that answers the first ``correct`` items right."""
    server = Server()

    def fake_run(
        launch: str, port: int, items: Sequence[Item], log: Path
    ) -> tuple[ExactMatch, list[ItemResult]]:
        server.launch = launch
        server.items = [i.index for i in items]
        log.write_text("served\n")
        results = _results(items, server.correct)
        return ExactMatch.of(results, 2.0, 123), results

    monkeypatch.setattr(exact_match, "run", fake_run)
    return server


@pytest.mark.parametrize(("correct", "code"), [(18 - MARGIN, 0), (18 - MARGIN - 1, 1)])
def test_the_gate_fails_below_the_baseline_minus_the_margin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    served: Server,
    correct: int,
    code: int,
) -> None:
    monkeypatch.setattr(gate, "BASELINE", _baseline(tmp_path / "baseline.json", 18))
    served.correct = correct
    out = tmp_path / "run"

    assert main(["--model", "qwen3-0.6b-4bit", "--out", str(out)]) == code

    assert served.items == list(ITEMS)
    launch = str(served.launch)
    assert "serve --model qwen3-0.6b-4bit" in launch
    assert "--max-num-seqs 1" in launch.split(" --port")[1]
    assert sorted(p.name for p in out.iterdir()) == [
        "env.json",
        "items.jsonl",
        "result.json",
        "server.log",
    ]
    result = GateResult.model_validate_json((out / "result.json").read_text())
    assert (result.setup.model, result.setup.items, result.exact_match.correct) == (
        "qwen3-0.6b-4bit",
        ITEMS,
        correct,
    )


@pytest.mark.parametrize(
    "change",
    [
        {"items": (*ITEMS[1:], 199)},
        {"model": "qwen3-0.6b-8bit"},
        {"max_tokens": 256},
        {"prompt_suffix": "\nAnswer:"},
        {"chat_template_kwargs": {"enable_thinking": True}},
        {"datasets": {"gsm8k/test-200.jsonl": "0" * 64}},
    ],
)
def test_a_baseline_from_another_setup_is_refused_before_the_server_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: Server,
    change: dict[str, object],
) -> None:
    monkeypatch.setattr(gate, "BASELINE", _baseline(tmp_path / "baseline.json", 20, **change))
    assert main(["--out", str(tmp_path / "run")]) == 2
    assert "baseline" in capsys.readouterr().err
    assert served.launch is None


def test_without_a_baseline_the_gate_records_the_run_and_exits_2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: Server,
) -> None:
    monkeypatch.setattr(gate, "BASELINE", tmp_path / "absent.json")
    out = tmp_path / "run"
    assert main(["--out", str(out)]) == 2
    assert "absent.json" in capsys.readouterr().err
    result = GateResult.model_validate_json((out / "result.json").read_text())
    assert result.setup == setup(BASELINE_MODEL)


def test_a_results_directory_with_files_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: Server,
) -> None:
    monkeypatch.setattr(gate, "BASELINE", _baseline(tmp_path / "baseline.json", 20))
    out = tmp_path / "run"
    out.mkdir()
    (out / "result.json").write_text("{}")
    assert main(["--out", str(out)]) == 2
    assert "already holds" in capsys.readouterr().err
    assert served.launch is None


def test_the_committed_baseline_is_a_clean_bf16_run_on_the_hosted_runner() -> None:
    record = gate.baseline()
    assert record is not None
    assert record.setup == setup(BASELINE_MODEL)
    run = gate.BASELINE.parent
    items = [ItemResult.model_validate_json(line) for line in (run / "items.jsonl").open()]
    assert [i.index for i in items] == list(ITEMS)
    assert record.exact_match.correct == sum(i.correct for i in items)
    env = json.loads((run / "env.json").read_text())
    assert (env["chip"], env["dirty"]) == ("Apple M1 (Virtual)", False)


def test_the_committed_4bit_runner_run_falls_under_the_threshold() -> None:
    record = gate.baseline()
    assert record is not None
    run = GateResult.model_validate_json(
        (gate.BASELINE.parent.parent / "t3-gate-runner-4bit/result.json").read_text()
    )
    assert run.setup == setup("qwen3-0.6b-4bit")
    assert run.exact_match.correct < record.exact_match.correct - MARGIN


def test_a_baseline_in_another_shape_is_refused_before_the_server_starts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: Server,
) -> None:
    old = tmp_path / "baseline.json"
    old.write_text('{"exact_match": {}}')
    monkeypatch.setattr(gate, "BASELINE", old)
    assert main(["--out", str(tmp_path / "run")]) == 2
    assert "baseline" in capsys.readouterr().err
    assert served.launch is None


def test_a_failed_request_stops_the_gate_without_a_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_run(
        launch: str, port: int, items: Sequence[Item], log: Path
    ) -> tuple[ExactMatch, list[ItemResult]]:
        log.write_text("503\n")
        raise RuntimeError("Server error '503 Service Unavailable'")

    monkeypatch.setattr(gate, "BASELINE", _baseline(tmp_path / "baseline.json", 18))
    monkeypatch.setattr(exact_match, "run", failing_run)
    out = tmp_path / "run"
    with pytest.raises(RuntimeError, match="503"):
        main(["--out", str(out)])
    assert sorted(p.name for p in out.iterdir()) == ["server.log"]
