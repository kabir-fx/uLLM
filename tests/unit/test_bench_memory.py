"""KV memory from a recording (decision 0042): each row's context, E8's waste in the pool,
and the working tensor's padding, checked against each step's own KV token count."""

from pathlib import Path
from typing import Literal

import pytest
from bench.memory import DecodeMoment, PoolMoment, chunk_memory, walk
from bench.regimes import ChunkSpan

from ullm.telemetry import events as ev
from ullm.telemetry.trace import frames_from, write


def _arrived(rid: str, prompt: int) -> ev.ReqArrived:
    return ev.ReqArrived(t=0, rid=rid, prompt_tokens=prompt, max_tokens=100)


def _step(
    kind: Literal["prefill", "decode"], rids: list[str], tokens: int, kv: int, t: float = 1
) -> ev.Step:
    return ev.Step(
        t=t,
        n=1,
        kind=kind,
        rids=rids,
        tokens=tokens,
        ms=1,
        waiting=0,
        running=len(rids),
        kv_tokens=kv,
    )


def _snapshot(states: list[int]) -> ev.KvSnapshot:
    return ev.KvSnapshot.build(1, ["a", "b"], bytes(states))


def test_rows_hold_their_prompt_after_prefill_and_one_more_token_each_decode() -> None:
    events: list[ev.Event] = [
        _arrived("a", 20),
        _step("prefill", ["a"], 20, 20),
        _arrived("b", 300),
        _step("prefill", ["b"], 300, 320),
        _step("decode", ["a", "b"], 2, 322),
    ]
    decodes, _ = walk(events, block_size=16)
    # The longest row holds 301 tokens, so the working tensor has 512 slots a row.
    assert decodes == [DecodeMoment(rows=2, tokens=322, padded_slots=2 * 512)]


def test_a_snapshot_counts_blocks_and_each_rows_empty_last_block_slots() -> None:
    events: list[ev.Event] = [
        _arrived("a", 20),
        _step("prefill", ["a"], 20, 20),
        _arrived("b", 32),
        _step("prefill", ["b"], 32, 52),
        _snapshot([0, 1, 1, 2, 3, 3, 4]),
    ]
    _, pools = walk(events, block_size=16)
    # a: 20 tokens, 12 empty slots in its second block; b: 32 tokens, none.
    assert pools == [PoolMoment(in_use=4, cached=2, empty_slots=12)]


def test_a_cached_prefix_still_counts_in_the_rows_context() -> None:
    # The step prefills 4 of 36 tokens; the row's KV holds all 36.
    events: list[ev.Event] = [_arrived("a", 36), _step("prefill", ["a"], 4, 36)]
    decodes, pools = walk(events, block_size=16)
    assert (decodes, pools) == ([], [])


def test_a_row_that_fills_its_capacity_exactly_grows_only_on_the_next_token() -> None:
    # The runner packs the batch at 255 tokens into 256 slots; the 256th token fits.
    events: list[ev.Event] = [
        _arrived("a", 255),
        _step("prefill", ["a"], 255, 255),
        _step("decode", ["a"], 1, 256),
        _step("decode", ["a"], 1, 257),
    ]
    decodes, _ = walk(events, block_size=16)
    assert [d.padded_slots for d in decodes] == [256, 512]


def test_ended_and_preempted_rows_leave_and_a_resumed_row_holds_its_context() -> None:
    events: list[ev.Event] = [
        _arrived("a", 10),
        _arrived("b", 10),
        _step("prefill", ["a"], 10, 10),
        _step("prefill", ["b"], 10, 20),
        _step("decode", ["a", "b"], 2, 22),
        ev.ReqPreempted(t=2, rid="b", completion_tokens=2, blocks_freed=1),
        ev.ReqAborted(t=2, rid="a", reason="client_disconnect", completion_tokens=2),
        # b resumes with its prompt and both sampled tokens: 12 tokens in KV.
        _step("prefill", ["b"], 12, 12),
        _step("decode", ["b"], 1, 13),
    ]
    decodes, _ = walk(events, block_size=16)
    assert decodes[-1] == DecodeMoment(rows=1, tokens=13, padded_slots=256)


def test_a_step_whose_kv_count_disagrees_with_the_rows_is_refused() -> None:
    events: list[ev.Event] = [
        _arrived("a", 20),
        _step("prefill", ["a"], 20, 20),
        _step("decode", ["a"], 1, 22),
    ]
    with pytest.raises(ValueError, match="kv_tokens"):
        walk(events, block_size=16)


@pytest.mark.mlx
def test_the_working_tensor_grows_in_the_runners_steps() -> None:
    from bench.memory import WORKING_STEP

    from ullm.runner.kv.batch import STEP

    assert WORKING_STEP == STEP


EPOCH_MS = 1_000_000  # t = 0 is unix 1000 s


def _hello() -> ev.Hello:
    return ev.Hello(
        t=0,
        replica="r",
        model="m",
        source="engine",
        version="0",
        commit=None,
        epoch_unix_ms=EPOCH_MS,
        limits=ev.Limits(max_num_seqs=16, max_prefill_tokens=4096, max_model_len=4096),
        kv=ev.KvInfo(block_size=16, num_blocks=64, capacity_tokens=1024),
        machine=None,
    )


def test_a_chunk_counts_only_what_falls_inside_its_span(tmp_path: Path) -> None:
    path = tmp_path / "ullm-0.jsonl.gz"
    events: list[ev.Event] = [
        _hello(),
        # Warm-up, before the span: its decode, hit and rows stay out.
        ev.ReqArrived(t=10, rid="w", prompt_tokens=300, max_tokens=9),
        ev.ReqAdmitted(t=10, rid="w", queue_ms=0, cached_tokens=0),
        _step("prefill", ["w"], 300, 300, t=20),
        _step("decode", ["w"], 1, 301, t=30),
        ev.ReqAborted(t=40, rid="w", reason="client_disconnect", completion_tokens=2),
        # Measured, inside the span from t = 1000 to 2000.
        ev.ReqArrived(t=1100, rid="a", prompt_tokens=40, max_tokens=9),
        ev.ReqAdmitted(t=1100, rid="a", queue_ms=0, cached_tokens=32),
        _step("prefill", ["a"], 8, 40, t=1200),
        _step("decode", ["a"], 1, 41, t=1300),
    ]
    write(path, frames_from(events, "r"))
    got = chunk_memory(path, ChunkSpan("ullm", 1001.0, 1002.0))
    assert got.padding == [1 - 41 / 256]
    assert got.working_slots == 256
    assert (got.cached_tokens, got.prompt_tokens, got.max_rows) == (32, 40, 1)


def test_kv_bytes_per_token_come_from_the_sessions_model(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys
    from types import SimpleNamespace

    from bench.memory import bytes_per_token

    from ullm.models import MODELS

    loaded = []

    def load_mlx(spec: object) -> tuple[object, None]:
        loaded.append(spec)
        return SimpleNamespace(info=lambda: SimpleNamespace(kv_bytes_per_token=7)), None

    monkeypatch.setitem(sys.modules, "ullm.runner.mlx_runner", SimpleNamespace(load_mlx=load_mlx))
    assert bytes_per_token("qwen3-1.7b-bf16") == 7
    assert loaded == [MODELS["qwen3-1.7b-bf16"]]
