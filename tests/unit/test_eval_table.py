"""M4-T2, M6-T2 and M6-T3: the quantization and structured-output tables, and the runs they
refuse (decisions 0040, 0047 and 0049)."""

from typing import Any, Literal

import pytest
from bench.schema import Power, RunEnv
from evals.schema import (
    EvalResult,
    ExactMatch,
    Latency,
    Perplexity,
    SchemaOutcome,
    SchemaValidity,
    StructuredResult,
    StructuredThroughput,
    ThroughputSide,
    ToolCallValidity,
)
from evals.table import Run, StructuredRun, ThroughputRun, structured_table, table

ENV = RunEnv(
    commit="abcdef0123456789",
    dirty=False,
    chip="Apple M4",
    cores=10,
    memory_gb=16.0,
    macos="27.2.1",
    python="3.12.8",
    libraries={"mlx": "0.32.4", "mlx-lm": "0.32.2"},
    power=Power(on_ac=True, battery_percent=90, low_power_mode=False, charging=True, lid_open=True),
    powermetrics=False,
    containers=None,
    top_processes=(),
    started="2026-11-28T08:00:00+00:00",
    ended="2026-11-28T08:20:00+00:00",
)


def _result(
    dtype: Literal["bf16", "8bit", "4bit"],
    correct: int,
    ppl: float,
    tok_s: float,
    footprint: int | None,
    valid: int,
) -> EvalResult:
    return EvalResult(
        model=f"qwen3-0.6b-{dtype}",
        repo=f"mlx-community/Qwen3-0.6B-{dtype}",
        revision="0" * 40,
        dtype=dtype,
        datasets={"gsm8k/test-200.jsonl": "aa", "wikitext-2/wiki.test.raw": "bb"},
        prompt_suffix="\nbox it",
        max_tokens=512,
        chat_template_kwargs={"enable_thinking": False},
        perplexity=Perplexity(
            window=1024,
            windows=292,
            tokens=298716,
            mean_nll=3.0,
            perplexity=ppl,
            standard_error=0.144,
        ),
        exact_match=ExactMatch(
            items=200,
            correct=correct,
            score=correct / 200,
            no_answer=6,
            truncated=7,
            output_tokens=51000,
            wall_s=1000.0,
            output_tok_s=tok_s,
            server_peak_footprint_bytes=footprint,
        ),
        tool_calls=ToolCallValidity(
            items=600,
            valid=valid,
            score=valid / 600,
            outcomes={
                "valid": valid,
                "off_schema": 3,
                "no_call": 590 - valid,
                "invalid_json": 1,
                "unknown_tool": 2,
                "missing_argument": 3,
                "unclosed": 1,
            },
            output_tokens=24000,
            wall_s=400.0,
        ),
    )


def _runs(**env_changes: Any) -> list[Run]:
    return [
        Run(
            _result("bf16", 129, 23.12, 70.4, 1_926_285_448, 564),
            ENV.model_copy(update=env_changes),
        ),
        Run(_result("8bit", 120, 23.5, 101.2, 1_100_000_000, 540), ENV),
        Run(_result("4bit", 90, 27.0, 150.0, 700_000_000, 300), ENV),
    ]


def test_the_table_has_one_column_per_quantization_with_every_figure() -> None:
    text = table(_runs())
    header, rule, *rows = text.splitlines()
    assert header == "| Qwen3-0.6B | bf16 | 8-bit | 4-bit |"
    assert rule == "|---|---|---|---|"
    assert rows[0] == "| WikiText-2 perplexity | 23.12 ± 0.14 | 23.50 ± 0.14 | 27.00 ± 0.14 |"
    assert rows[1] == "| GSM8K exact match, 200 items | 64.5% ± 3.4 | 60.0% ± 3.5 | 45.0% ± 3.5 |"
    assert rows[2] == "| No answer / cut off at 512 tokens | 6 / 7 | 6 / 7 | 6 / 7 |"
    assert (
        rows[3] == "| BFCL tool calls valid, 600 items | 94.0% ± 1.0 | 90.0% ± 1.2 | 50.0% ± 2.0 |"
    )
    assert (
        rows[4]
        == "| No call / malformed / off the schema | 26 / 7 / 3 | 50 / 7 / 3 | 290 / 7 / 3 |"
    )
    assert rows[5] == "| Output tok/s, one request at a time | 70.4 | 101.2 | 150.0 |"
    assert rows[6] == "| Server peak footprint | 1.79 GiB | 1.02 GiB | 0.65 GiB |"
    assert "commit `abcdef0`" in text
    assert "Apple M4, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2" in text
    assert "on AC power, Low Power Mode off" in text
    assert "the prefix cache, on by default, holds after the 200 GSM8K prompts" in text


def test_the_columns_follow_bf16_8bit_4bit_whatever_order_the_runs_come_in() -> None:
    assert table(list(reversed(_runs()))) == table(_runs())


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"power": ENV.power.model_copy(update={"on_ac": False})}, "AC power"),
        ({"power": ENV.power.model_copy(update={"on_ac": None})}, "AC power"),
        ({"power": ENV.power.model_copy(update={"low_power_mode": True})}, "Low Power Mode"),
        ({"power": ENV.power.model_copy(update={"low_power_mode": None})}, "Low Power Mode"),
        ({"dirty": True}, "dirty"),
        ({"commit": "1234567"}, "one setup"),
        ({"macos": "27.3"}, "one setup"),
        ({"libraries": {"mlx": "0.33.0", "mlx-lm": "0.32.2"}}, "one setup"),
        ({"libraries": {"mlx": "0.32.4", "mlx-lm": "0.33.0"}}, "one setup"),
        ({"chip": "Apple M4 Pro"}, "one setup"),
        ({"memory_gb": 24.0}, "one setup"),
    ],
)
def test_a_run_outside_the_conditions_or_the_setup_is_refused(
    change: dict[str, Any], reason: str
) -> None:
    with pytest.raises(SystemExit, match=reason):
        table(_runs(**change))


@pytest.mark.parametrize(
    "field",
    [
        {"max_tokens": 256},
        {"prompt_suffix": "\nother"},
        {"chat_template_kwargs": {"enable_thinking": True}},
        {"datasets": {"gsm8k/test-200.jsonl": "cc", "wikitext-2/wiki.test.raw": "bb"}},
    ],
)
def test_runs_with_different_eval_settings_are_refused(field: dict[str, Any]) -> None:
    runs = _runs()
    runs[1] = Run(runs[1].result.model_copy(update=field), runs[1].env)
    with pytest.raises(SystemExit, match="one setup"):
        table(runs)


@pytest.mark.parametrize(
    ("part", "field"),
    [("perplexity", "window"), ("exact_match", "items"), ("tool_calls", "items")],
)
def test_runs_with_a_different_window_or_item_count_are_refused(part: str, field: str) -> None:
    runs = _runs()
    old = getattr(runs[1].result, part)
    new = old.model_copy(update={field: getattr(old, field) // 2})
    runs[1] = Run(runs[1].result.model_copy(update={part: new}), runs[1].env)
    with pytest.raises(SystemExit, match="one setup"):
        table(runs)


def test_the_exact_match_error_uses_the_runs_own_item_count() -> None:
    runs = []
    for r in _runs():
        em = r.result.exact_match.model_copy(update={"items": 100, "correct": 50, "score": 0.5})
        runs.append(Run(r.result.model_copy(update={"exact_match": em}), r.env))
    row = table(runs).splitlines()[3]
    assert row == "| GSM8K exact match, 100 items | 50.0% ± 5.0 | 50.0% ± 5.0 | 50.0% ± 5.0 |"


def test_each_quantization_appears_exactly_once() -> None:
    runs = _runs()
    with pytest.raises(SystemExit, match="bf16, 8bit, 4bit"):
        table(runs[:2])
    with pytest.raises(SystemExit, match="bf16, 8bit, 4bit"):
        table([runs[0], runs[0], runs[2]])


def test_a_run_without_the_server_footprint_is_refused() -> None:
    runs = _runs()
    em = runs[2].result.exact_match.model_copy(update={"server_peak_footprint_bytes": None})
    runs[2] = Run(runs[2].result.model_copy(update={"exact_match": em}), runs[2].env)
    with pytest.raises(SystemExit, match="footprint"):
        table(runs)


def test_a_run_without_tool_calls_is_refused() -> None:
    runs = _runs()
    runs[1] = Run(runs[1].result.model_copy(update={"tool_calls": None}), runs[1].env)
    with pytest.raises(SystemExit, match=r"qwen3-0\.6b-8bit has no tool-call results"):
        table(runs)


# --- M6-T3: structured output (decision 0049) ---------------------------------------


def _validity(valid: int, refused: int = 0, fenced: int = 0) -> SchemaValidity:
    outcomes: dict[SchemaOutcome, int] = {
        "valid": valid,
        "invalid": 1,
        "not_json": 199 - valid - refused,
        "truncated": 0,
        "refused": refused,
    }
    return SchemaValidity(
        items=200,
        valid=valid,
        score=valid / 200,
        outcomes=outcomes,
        valid_in_fence=fenced,
        output_tokens=20000,
        wall_s=300.0,
    )


def _structured(dtype: Literal["bf16", "8bit", "4bit"], valid: int) -> StructuredRun:
    tools = _result(dtype, 100, 23.0, 70.0, 1, 550).tool_calls
    assert tools is not None
    result = StructuredResult(
        model=f"qwen3-0.6b-{dtype}",
        repo=f"mlx-community/Qwen3-0.6B-{dtype}",
        revision="0" * 40,
        dtype=dtype,
        datasets={"jsonschemabench/a.jsonl": "aa"},
        system_prompt="You need to generate a JSON object that matches the schema below.",
        max_tokens=512,
        chat_template_kwargs={"enable_thinking": False},
        constrained=_validity(valid, refused=4),
        free=_validity(2, fenced=150),
        tools_required=tools,
    )
    return StructuredRun(result, ENV)


def _side(tok_s: float, p50: float) -> ThroughputSide:
    return ThroughputSide(
        requests=200,
        output_tokens=30000,
        wall_s=100.0,
        output_tok_s=tok_s,
        ttft=Latency(p50_ms=200.0, p99_ms=900.0),
        tpot=Latency(p50_ms=p50, p99_ms=p50 * 2),
        outcomes={"valid": 190, "invalid": 0, "not_json": 0, "truncated": 10, "refused": 0},
    )


THROUGHPUT = ThroughputRun(
    StructuredThroughput(
        model="qwen3-0.6b-bf16",
        concurrency=8,
        max_num_seqs=8,
        max_tokens=512,
        constrained=_side(250.0, 28.0),
        free=_side(300.0, 25.0),
    ),
    ENV,
)


def _structured_runs() -> list[StructuredRun]:
    return [_structured("bf16", 180), _structured("8bit", 178), _structured("4bit", 150)]


def test_the_structured_table_has_one_column_per_quantization() -> None:
    text = structured_table(_structured_runs(), THROUGHPUT)
    header, _, *rows = text.splitlines()
    assert header == "| Qwen3-0.6B | bf16 | 8-bit | 4-bit |"
    assert rows[0] == (
        "| JSONSchemaBench valid, 200 schemas, constrained | 90.0% ± 2.1 | 89.0% ± 2.2"
        " | 75.0% ± 3.1 |"
    )
    assert (
        rows[1]
        == "| Refused / cut off / invalid, constrained | 4 / 0 / 1 | 4 / 0 / 1 | 4 / 0 / 1 |"
    )
    assert rows[2] == "| The same schemas, free (`text`) | 1.0% ± 0.7 | 1.0% ± 0.7 | 1.0% ± 0.7 |"
    assert rows[3].startswith(
        "| Free: not JSON (of them, valid inside a ```json fence) / cut off | 197 (150) / 0 |"
    )
    assert rows[4].startswith("| BFCL valid, `tool_choice: required`, 600 items | 91.7% ± 1.1 |")
    assert "output 250.0 tok/s constrained, 300.0 free" in text
    assert "TPOT p50 28.0 and 25.0 ms, p99 56.0 and 50.0 ms" in text
    assert "commit `abcdef0`" in text


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"dirty": True}, "dirty"),
        ({"power": ENV.power.model_copy(update={"on_ac": False})}, "AC power"),
        ({"commit": "1234567"}, "one setup"),
    ],
)
def test_a_structured_run_outside_the_conditions_or_the_setup_is_refused(
    change: dict[str, Any], reason: str
) -> None:
    runs = _structured_runs()
    runs[0] = StructuredRun(runs[0].result, ENV.model_copy(update=change))
    with pytest.raises(SystemExit, match=reason):
        structured_table(runs, THROUGHPUT)


def test_a_throughput_run_from_another_commit_or_a_dirty_tree_is_refused() -> None:
    other = ThroughputRun(THROUGHPUT.result, ENV.model_copy(update={"commit": "1234567"}))
    with pytest.raises(SystemExit, match="commit and machine"):
        structured_table(_structured_runs(), other)
    dirty = ThroughputRun(THROUGHPUT.result, ENV.model_copy(update={"dirty": True}))
    with pytest.raises(SystemExit, match="dirty"):
        structured_table(_structured_runs(), dirty)


def test_the_structured_table_needs_each_quantization_once() -> None:
    with pytest.raises(SystemExit, match="bf16, 8bit, 4bit"):
        structured_table(_structured_runs()[:2], THROUGHPUT)
