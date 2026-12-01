"""E5: the engine loop, run on the test thread with tickets queued in advance."""

import base64
import dataclasses
import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from queue import SimpleQueue
from typing import Any

import pytest
from tests.constraints import FailsOnCall, Script
from tests.recording import RecordingRunner, tokens_by_rid

from ullm.core.engine import (
    Abort,
    Delta,
    Engine,
    EngineConfig,
    Failed,
    Finished,
    Load,
    Output,
    SetLimits,
    Shutdown,
    Submit,
    Ticket,
)
from ullm.core.scheduler import Scheduler
from ullm.runner.base import Detokenizer, Runner, RunnerInfo, SamplingParams
from ullm.runner.fake_runner import FakeDetokenizer, FakeRunner, Latency
from ullm.telemetry import events as ev
from ullm.telemetry.bus import TelemetryClock
from ullm.telemetry.check import TraceReport, check_trace
from ullm.telemetry.trace import frames_from

GREEDY = SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=None)


def _submit(**changes: Any) -> Submit:
    fields: dict[str, Any] = {
        "rid": "r1-0",
        "prompt": (1, 2),
        "sampling": GREEDY,
        "max_tokens": 4,
        "stop": (),
    }
    return Submit(**(fields | changes))


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"rid": ""}, "rid"),
        ({"rid": 3}, "rid"),
        ({"prompt": ()}, "prompt"),
        ({"prompt": [1, 2]}, "prompt"),
        ({"prompt": (1, True)}, "prompt"),
        ({"prompt": (1, -1)}, "prompt"),
        ({"sampling": {"temperature": 0.0}}, "sampling"),
        ({"max_tokens": 0}, "max_tokens"),
        ({"max_tokens": 2.0}, "max_tokens"),
        ({"stop": ["x"]}, "stop"),
        ({"stop": ("",)}, "stop"),
        ({"trace": 1}, "trace"),
        ({"tenant": b"acme"}, "tenant"),
        ({"cache_salt": ""}, "cache_salt"),
        ({"cache_salt": b"a"}, "cache_salt"),
        ({"cache_salt": "x" * 257}, "cache_salt"),
        ({"cache_salt": "\ud800"}, "cache_salt"),
        ({"constraint": "json"}, "constraint"),
    ],
    ids=repr,
)
def test_a_malformed_submit_is_refused(changes: dict[str, Any], field: str) -> None:
    with pytest.raises(ValueError, match=field):
        _submit(**changes)


def test_a_well_formed_submit_is_built() -> None:
    assert _submit(trace="00-a-b-01", tenant="acme", cache_salt="a").prompt == (1, 2)
    assert _submit(cache_salt="x" * 256).cache_salt == "x" * 256


# --- the loop ---------------------------------------------------------------------

INFO = RunnerInfo(model_id="fake", vocab_size=50, eos_token_ids=frozenset({0}), max_model_len=256)
FAST = Latency(
    prefill_base_ms=1.0, prefill_per_token_ms=0.1, decode_base_ms=2.0, decode_per_row_ms=0.5
)
OnDeliver = Callable[[Sequence[tuple[str, Output]], "SimpleQueue[Ticket]"], None]


@dataclass
class Ran:
    runner: RecordingRunner
    events: list[ev.Event]
    outputs: dict[str, list[Output]]
    delivers: list[tuple[tuple[str, Output], ...]]

    def report(self) -> TraceReport:
        return check_trace(frames_from(self.events, "r1"))

    def text(self, rid: str) -> str:
        return "".join(o.text for o in self.outputs[rid] if isinstance(o, Delta | Finished))


def _shutdown_when_all_end(submits: int) -> OnDeliver:
    ended = 0

    def on_deliver(batch: Sequence[tuple[str, Output]], inbound: "SimpleQueue[Ticket]") -> None:
        nonlocal ended
        ended += sum(isinstance(o, Finished | Failed) for _, o in batch)
        if ended == submits:
            inbound.put(Shutdown())

    return on_deliver


def _run(
    tickets: list[Ticket],
    on_deliver: OnDeliver | None = None,
    runner: Runner | None = None,
    new_detokenizer: Callable[[], Detokenizer] = FakeDetokenizer,
    inbound: "SimpleQueue[Ticket] | None" = None,
    config: EngineConfig | None = None,
    clock: TelemetryClock | None = None,
) -> Ran:
    recording = RecordingRunner(runner or FakeRunner(INFO, FAST, sleep=lambda s: None))
    inbound = inbound if inbound is not None else SimpleQueue()
    for ticket in tickets:
        inbound.put(ticket)
    hook = on_deliver or _shutdown_when_all_end(sum(isinstance(t, Submit) for t in tickets))
    ran = Ran(recording, [], {}, [])

    def deliver(batch: Sequence[tuple[str, Output]], load: Load) -> None:
        ran.delivers.append(tuple(batch))
        for rid, out in batch:
            ran.outputs.setdefault(rid, []).append(out)
        hook(batch, inbound)

    engine = Engine(
        recording,
        new_detokenizer,
        config or EngineConfig(),
        inbound,
        deliver,
        ran.events.append,
        clock,
    )
    engine.run()
    return ran


def _ends_once(outputs: list[Output]) -> Output:
    """The one terminal output, last, after only deltas."""
    *deltas, last = outputs
    assert all(isinstance(o, Delta) and o.text for o in deltas)
    assert isinstance(last, Finished | Failed)
    return last


def test_every_submit_finishes_with_its_own_tokens() -> None:
    tickets: list[Ticket] = [
        _submit(rid=f"r1-{i}", max_tokens=1 + 3 * i, sampling=_seeded(i)) for i in range(4)
    ]
    ran = _run(tickets)
    sampled = tokens_by_rid(ran.events, ran.runner.steps)
    for i in range(4):
        rid = f"r1-{i}"
        last = _finished(ran, rid)
        assert last == Finished(
            text=f" t{sampled[rid][-1]}",
            reason="length",
            prompt_tokens=2,
            completion_tokens=1 + 3 * i,
            cached_tokens=0,
            phases=last.phases,
        )
        assert ran.text(rid) == "".join(f" t{t}" for t in sampled[rid])
        assert len(sampled[rid]) == 1 + 3 * i
    assert ran.report().problems == []
    assert ran.runner.adds == ran.runner.releases == 4
    assert ran.runner.live == set()


def test_step_events_count_the_kv_after_each_step() -> None:
    ran = _run([_submit(prompt=(1, 2, 3), max_tokens=4)])
    steps = [e for e in ran.events if isinstance(e, ev.Step)]
    assert [(e.kind, e.tokens, e.kv_tokens) for e in steps] == [
        ("prefill", 3, 3),
        ("decode", 1, 4),
        ("decode", 1, 5),
        ("decode", 1, 6),
    ]


class _OddTokensOnly:
    """Holds back every even token, as a detokenizer holds an unfinished character."""

    def add(self, token: int) -> str:
        return f" t{token}" if token % 2 else ""

    def flush(self) -> str:
        return ""


def test_a_chunk_with_no_text_sends_no_delta() -> None:
    ran = _run([_submit(max_tokens=30)], new_detokenizer=_OddTokensOnly)
    sampled = tokens_by_rid(ran.events, ran.runner.steps)["r1-0"]
    assert any(t % 2 == 0 for t in sampled[:-1])
    _ends_once(ran.outputs["r1-0"])
    assert ran.text("r1-0") == "".join(f" t{t}" for t in sampled if t % 2)


class _CountingQueue(SimpleQueue[Ticket]):
    blocking_gets = 0

    def get(self, block: bool = True, timeout: float | None = None) -> Ticket:
        if block:
            self.blocking_gets += 1
        return super().get(block, timeout)


def test_the_loop_waits_on_the_queue_only_when_idle() -> None:
    inbound = _CountingQueue()
    _run([_submit(max_tokens=5)], inbound=inbound)
    # Once at the start, once after the reply ended: never while it ran, and never a spin.
    assert inbound.blocking_gets == 2


def test_the_trace_starts_with_hello() -> None:
    ran = _run([_submit()])
    hello = ran.events[0]
    assert isinstance(hello, ev.Hello)
    assert (hello.replica, hello.source, hello.model) == ("r1", "engine", "fake")
    assert hello.limits == ev.Limits(max_num_seqs=16, max_prefill_tokens=256, max_model_len=256)
    # Without a pool size, the pool holds as many tokens as the slot budget (0035).
    assert hello.kv == ev.KvInfo(block_size=16, num_blocks=2560, capacity_tokens=40_960)


def test_an_abort_of_a_waiting_request_fails_it_without_touching_the_runner() -> None:
    ran = _run([_submit(rid="r1-0"), _submit(rid="r1-1"), Abort("r1-1")])
    assert ran.outputs["r1-1"] == [Failed("client_disconnect")]
    assert isinstance(_ends_once(ran.outputs["r1-0"]), Finished)
    assert ran.runner.adds == ran.runner.releases == 1
    assert ran.report().problems == []


def test_an_abort_of_a_running_request_releases_it_and_ends_its_stream() -> None:
    def abort_after_first_delta(
        batch: Sequence[tuple[str, Output]], inbound: "SimpleQueue[Ticket]"
    ) -> None:
        for rid, out in batch:
            if isinstance(out, Delta):
                inbound.put(Abort(rid))
            if isinstance(out, Failed):
                inbound.put(Shutdown())

    ran = _run([_submit(max_tokens=50)], on_deliver=abort_after_first_delta)
    assert _ends_once(ran.outputs["r1-0"]) == Failed("client_disconnect")
    assert ran.runner.adds == ran.runner.releases == 1
    assert ran.report().problems == []


def test_an_abort_for_an_ended_request_is_ignored() -> None:
    def abort_after_end(
        batch: Sequence[tuple[str, Output]], inbound: "SimpleQueue[Ticket]"
    ) -> None:
        if any(isinstance(o, Finished) for _, o in batch):
            inbound.put(Abort("r1-0"))
            inbound.put(Shutdown())

    ran = _run([_submit()], on_deliver=abort_after_end)
    assert isinstance(_ends_once(ran.outputs["r1-0"]), Finished)
    assert ran.report().problems == []


def test_shutdown_fails_every_live_request() -> None:
    ran = _run([_submit(rid="r1-0"), _submit(rid="r1-1"), Shutdown()], on_deliver=lambda b, q: None)
    assert ran.outputs == {
        "r1-0": [Failed("shutdown")],
        "r1-1": [Failed("shutdown")],
    }
    assert ran.runner.adds == ran.runner.releases
    assert ran.report().problems == []


def test_a_runner_failure_fails_only_the_requests_in_that_step() -> None:
    calls = 0

    def fail_third_step(seconds: float) -> None:
        nonlocal calls
        calls += 1
        if calls == 3:
            raise RuntimeError("the GPU fell over")

    runner = FakeRunner(INFO, FAST, sleep=fail_third_step)
    submits: list[Ticket] = [_submit(rid="r1-0", max_tokens=5), _submit(rid="r1-1")]
    # At batch size 1 the third step is r1-0's second decode while r1-1 waits.
    ran = _run(submits, runner=runner, config=EngineConfig(max_num_seqs=1))
    assert _ends_once(ran.outputs["r1-0"]) == Failed("error")
    assert isinstance(_ends_once(ran.outputs["r1-1"]), Finished)
    assert ran.runner.adds == ran.runner.releases == 2
    assert ran.report().problems == []


class _AddFails(RecordingRunner):
    def add(self, seq: int, sampling: SamplingParams) -> None:
        raise RuntimeError("a bug")


def test_a_bug_in_the_loop_aborts_every_live_request_in_the_trace_and_raises() -> None:
    events: list[ev.Event] = []
    inbound: SimpleQueue[Ticket] = SimpleQueue()
    inbound.put(_submit(rid="r1-0"))
    inbound.put(_submit(rid="r1-1"))
    engine = Engine(
        _AddFails(FakeRunner(INFO, FAST, sleep=lambda s: None)),
        FakeDetokenizer,
        EngineConfig(),
        inbound,
        lambda batch, load: None,
        events.append,
    )
    with pytest.raises(RuntimeError, match="a bug"):
        engine.run()
    aborted = [e for e in events if isinstance(e, ev.ReqAborted)]
    assert sorted((e.rid, e.reason) for e in aborted) == [("r1-0", "error"), ("r1-1", "error")]
    assert check_trace(frames_from(events, "r1")).problems == []


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"max_num_seqs": 0}, "max_num_seqs"),
        ({"max_num_seqs": True}, "max_num_seqs"),
        ({"max_num_seqs": 2.0}, "max_num_seqs"),
        ({"max_kv_slots": 0}, "max_kv_slots"),
        ({"max_kv_slots": True}, "max_kv_slots"),
        ({"kv_pool_bytes": 0}, "kv_pool_bytes"),
        ({"kv_pool_bytes": True}, "kv_pool_bytes"),
        ({"kv_pool_bytes": 1.5}, "kv_pool_bytes"),
        ({"prefix_cache": 1}, "prefix_cache"),
        ({"prefix_cache": "off"}, "prefix_cache"),
    ],
    ids=repr,
)
def test_the_config_refuses_a_malformed_limit(changes: dict[str, Any], field: str) -> None:
    with pytest.raises(ValueError, match=field):
        EngineConfig(**changes)


def _ticking(ms: float) -> TelemetryClock:
    """A clock that moves ``ms`` forward each time anyone reads it."""
    now = 0.0

    def monotonic() -> float:
        nonlocal now
        now += ms / 1000
        return now

    return TelemetryClock(0.0, 0, monotonic)


def _snapshots(events: list[ev.Event]) -> list[ev.KvSnapshot]:
    return [e for e in events if isinstance(e, ev.KvSnapshot)]


def _states(snapshot: ev.KvSnapshot) -> bytes:
    return base64.b64decode(snapshot.states)


def test_snapshots_name_the_running_owners_and_end_with_none() -> None:
    tickets: list[Ticket] = [_submit(rid=f"r1-{i}", max_tokens=40) for i in range(4)]
    ran = _run(tickets, clock=_ticking(5))
    snapshots = _snapshots(ran.events)
    hello = next(e for e in ran.events if isinstance(e, ev.Hello))
    assert len(snapshots) >= 3
    assert {s.num_blocks for s in snapshots} == {hello.kv.num_blocks}
    assert any(len(s.owners) == 4 for s in snapshots)
    last = snapshots[-1]
    assert last.owners == []
    assert set(_states(last)) <= {ev.BLOCK_FREE, ev.BLOCK_CACHED}
    assert check_trace(frames_from(ran.events, "r1")).problems == []


def test_snapshots_come_at_most_15_a_second_and_only_on_a_change() -> None:
    tickets: list[Ticket] = [_submit(rid=f"r1-{i}", max_tokens=60) for i in range(3)]
    ran = _run(tickets, clock=_ticking(5))
    snapshots = _snapshots(ran.events)
    busy = snapshots[:-1]  # the last one comes as the engine goes idle
    assert len(busy) >= 2
    assert all(b.t - a.t >= 1000 / 15 for a, b in itertools.pairwise(busy))
    assert all(
        (a.owners, a.states) != (b.owners, b.states) for a, b in itertools.pairwise(snapshots)
    )


def test_the_engine_builds_at_most_15_snapshots_a_second_while_busy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    builds: list[None] = []
    kv_states = Scheduler.kv_states

    def counted(self: Scheduler) -> tuple[tuple[str, ...], bytes]:
        builds.append(None)
        return kv_states(self)

    monkeypatch.setattr(Scheduler, "kv_states", counted)
    tickets: list[Ticket] = [_submit(rid=f"r1-{i}", max_tokens=60) for i in range(3)]
    ran = _run(tickets, clock=_ticking(5))
    span_ms = max(e.t for e in ran.events)
    # One build at construction and one as the engine goes idle, beside the throttled ones.
    assert len(builds) <= span_ms / (1000 / 15) + 3


def test_each_snapshot_owner_holds_the_blocks_of_its_own_request() -> None:
    # Prompts of 1, 4 and 10 blocks, each of its own token so none is shared, with 10 tokens
    # to add: their block counts cannot overlap.
    sizes = {"r1-0": 16, "r1-1": 64, "r1-2": 160}
    tickets: list[Ticket] = [
        _submit(rid=rid, prompt=(i + 1,) * n, max_tokens=10)
        for i, (rid, n) in enumerate(sizes.items())
    ]
    ran = _run(tickets, clock=_ticking(30))
    checked = 0
    for snapshot in _snapshots(ran.events):
        states = _states(snapshot)
        for i, rid in enumerate(snapshot.owners):
            held = states.count(ev.BLOCK_OWNED_BASE + i)
            assert sizes[rid] // 16 <= held <= (sizes[rid] + 10 + 15) // 16, (rid, held)
            checked += 1
    assert checked >= 3


def test_the_engine_going_idle_emits_its_last_change_at_once() -> None:
    ran = _run([_submit(rid="r1-0", max_tokens=3)], clock=_ticking(0))
    *_, finished, snapshot = [
        e for e in ran.events if isinstance(e, ev.ReqFinished | ev.KvSnapshot)
    ]
    assert isinstance(finished, ev.ReqFinished)
    assert isinstance(snapshot, ev.KvSnapshot)
    assert snapshot.owners == []


def test_the_config_refuses_more_rows_than_a_kv_snapshot_can_name() -> None:
    EngineConfig(max_num_seqs=ev.MAX_OWNERS)
    with pytest.raises(ValueError, match="max_num_seqs"):
        EngineConfig(max_num_seqs=ev.MAX_OWNERS + 1)


def test_the_engine_refuses_a_slot_budget_that_a_legal_request_could_never_fit() -> None:
    with pytest.raises(ValueError, match="max_kv_slots"):
        Engine(
            FakeRunner(INFO, FAST, sleep=lambda s: None),
            FakeDetokenizer,
            EngineConfig(max_kv_slots=INFO.max_model_len - 1),
            SimpleQueue(),
            lambda batch, load: None,
            lambda event: None,
        )


SIZED = dataclasses.replace(INFO, kv_bytes_per_token=100)  # 1,600 bytes a block


def _engine(info: RunnerInfo, config: EngineConfig) -> Engine:
    return Engine(
        FakeRunner(info, FAST, sleep=lambda s: None),
        FakeDetokenizer,
        config,
        SimpleQueue(),
        lambda batch, load: None,
        lambda event: None,
    )


def test_the_pool_takes_the_whole_blocks_its_byte_budget_holds() -> None:
    ran = _run(
        [_submit()],
        runner=FakeRunner(SIZED, FAST, sleep=lambda s: None),
        config=EngineConfig(kv_pool_bytes=20 * 1600 + 1599),
    )
    hello = ran.events[0]
    assert isinstance(hello, ev.Hello)
    assert hello.kv == ev.KvInfo(block_size=16, num_blocks=20, capacity_tokens=320)


def test_the_engine_refuses_a_byte_budget_for_a_runner_that_reports_no_kv_bytes() -> None:
    with pytest.raises(ValueError, match="kv_bytes_per_token"):
        _engine(INFO, EngineConfig(kv_pool_bytes=1 << 30))


def test_the_engine_refuses_a_pool_that_a_legal_request_could_never_fit() -> None:
    # max_model_len 256 needs 16 blocks of 16 tokens.
    _engine(SIZED, EngineConfig(kv_pool_bytes=16 * 1600))
    with pytest.raises(ValueError, match="kv_pool_bytes"):
        _engine(SIZED, EngineConfig(kv_pool_bytes=16 * 1600 - 1))
    # 250 tokens still take 16 blocks: the last one is partial.
    odd = dataclasses.replace(SIZED, max_model_len=250)
    with pytest.raises(ValueError, match="kv_pool_bytes"):
        _engine(odd, EngineConfig(max_kv_slots=250, kv_pool_bytes=15 * 1600))


def test_every_load_carries_the_pool_and_an_idle_engine_holds_no_block() -> None:
    loads: list[Load] = []
    inbound: SimpleQueue[Ticket] = SimpleQueue()
    inbound.put(_submit(max_tokens=20))
    on_deliver = _shutdown_when_all_end(1)

    def deliver(batch: Sequence[tuple[str, Output]], load: Load) -> None:
        loads.append(load)
        on_deliver(batch, inbound)

    engine = Engine(
        FakeRunner(INFO, FAST, sleep=lambda s: None),
        FakeDetokenizer,
        EngineConfig(),
        inbound,
        deliver,
        lambda event: None,
    )
    assert engine.load().kv.free == engine.load().kv.num_blocks == 2560
    engine.run()
    assert max(load.kv.in_use for load in loads) == 2  # 2 prompt tokens and 19 decoded: 21 slots
    assert loads[-1].kv.free == 2560


def _decode_rows(ran: Ran) -> list[int]:
    return [len(s.rids) for s in ran.events if isinstance(s, ev.Step) and s.kind == "decode"]


def test_concurrent_requests_decode_in_one_batch_and_reply_as_they_would_alone() -> None:
    submits = [_submit(rid=f"r1-{i}", prompt=(i + 1, 2), max_tokens=6) for i in range(4)]
    batched = _run(list(submits), config=EngineConfig(max_num_seqs=4))
    alone = _run(list(submits), config=EngineConfig(max_num_seqs=1))
    assert max(_decode_rows(batched)) == 4
    assert max(_decode_rows(alone)) == 1
    for i in range(4):
        assert isinstance(_ends_once(batched.outputs[f"r1-{i}"]), Finished)
        assert batched.text(f"r1-{i}") == alone.text(f"r1-{i}")
    assert batched.runner.adds == batched.runner.releases == 4
    assert batched.report().problems == []


def test_a_batch_never_grows_past_max_num_seqs() -> None:
    submits: list[Ticket] = [_submit(rid=f"r1-{i}", max_tokens=8) for i in range(5)]
    ran = _run(submits, config=EngineConfig(max_num_seqs=2))
    hello = ran.events[0]
    assert isinstance(hello, ev.Hello)
    assert hello.limits.max_num_seqs == 2
    assert max(_decode_rows(ran)) == 2
    assert all(isinstance(_ends_once(ran.outputs[f"r1-{i}"]), Finished) for i in range(5))
    assert ran.report().problems == []


def test_a_failed_batched_decode_fails_every_row_and_the_waiting_request_still_finishes() -> None:
    calls = 0

    def fail_the_first_decode(seconds: float) -> None:
        nonlocal calls
        calls += 1
        if calls == 4:  # three prefills, one per step, then the decode of all three
            raise RuntimeError("the GPU fell over")

    runner = FakeRunner(INFO, FAST, sleep=fail_the_first_decode)
    submits: list[Ticket] = [_submit(rid=f"r1-{i}", max_tokens=8) for i in range(4)]
    ran = _run(submits, runner=runner, config=EngineConfig(max_num_seqs=3))
    for i in range(3):
        assert ran.outputs[f"r1-{i}"][-1] == Failed("error")
    assert isinstance(_ends_once(ran.outputs["r1-3"]), Finished)
    assert ran.runner.adds == ran.runner.releases == 4
    assert ran.report().problems == []


def test_the_config_refuses_a_bound_below_one() -> None:
    with pytest.raises(ValueError, match="max_in_flight"):
        EngineConfig(max_in_flight=0)


def _seeded(seed: int) -> SamplingParams:
    return SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=seed)


def test_a_failed_prefill_releases_its_sequence_and_fails_only_that_request() -> None:
    calls = 0

    def fail_first_step(seconds: float) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("the GPU fell over")

    runner = FakeRunner(INFO, FAST, sleep=fail_first_step)
    ran = _run([_submit(rid="r1-0"), _submit(rid="r1-1")], runner=runner)
    assert ran.outputs["r1-0"] == [Failed("error")]
    assert isinstance(_ends_once(ran.outputs["r1-1"]), Finished)
    assert ran.runner.adds == ran.runner.releases == 2
    assert ran.report().problems == []


class _ReleaseFails(RecordingRunner):
    def release(self, seq: int, freed: tuple[int, ...]) -> None:
        raise RuntimeError("a bug in release")


def test_a_bug_after_a_reply_finishes_still_raises_the_bug_and_ends_the_others() -> None:
    events: list[ev.Event] = []
    inbound: SimpleQueue[Ticket] = SimpleQueue()
    inbound.put(_submit(rid="r1-0", max_tokens=1))
    inbound.put(_submit(rid="r1-1"))
    engine = Engine(
        _ReleaseFails(FakeRunner(INFO, FAST, sleep=lambda s: None)),
        FakeDetokenizer,
        EngineConfig(),
        inbound,
        lambda batch, load: None,
        events.append,
    )
    with pytest.raises(RuntimeError, match="a bug in release"):
        engine.run()
    aborted = [(e.rid, e.reason) for e in events if isinstance(e, ev.ReqAborted)]
    assert aborted == [("r1-1", "error")]
    assert check_trace(frames_from(events, "r1")).problems == []


def test_a_duplicate_rid_is_a_bug_that_stops_the_engine_instead_of_hanging_it() -> None:
    ran_events: list[ev.Event] = []
    inbound: SimpleQueue[Ticket] = SimpleQueue()
    inbound.put(_submit(rid="r1-0"))
    inbound.put(_submit(rid="r1-0"))
    engine = Engine(
        RecordingRunner(FakeRunner(INFO, FAST, sleep=lambda s: None)),
        FakeDetokenizer,
        EngineConfig(),
        inbound,
        lambda batch, load: None,
        ran_events.append,
    )
    with pytest.raises(ValueError, match="r1-0"):
        engine.run()
    assert check_trace(frames_from(ran_events, "r1")).problems == []


def test_a_submit_past_max_model_len_is_a_bug_that_stops_the_engine_instead_of_spinning() -> None:
    # The client refuses it; one that gets past would never fit the slot budget (0020).
    inbound: SimpleQueue[Ticket] = SimpleQueue()
    inbound.put(_submit(max_tokens=INFO.max_model_len))
    engine = Engine(
        FakeRunner(INFO, FAST, sleep=lambda s: None),
        FakeDetokenizer,
        EngineConfig(max_kv_slots=INFO.max_model_len),
        inbound,
        lambda batch, load: None,
        lambda event: None,
    )
    with pytest.raises(ValueError, match="max_model_len"):
        engine.run()


def test_events_are_timed_on_the_clock_it_is_given() -> None:
    now = [50.0]
    clock = TelemetryClock(epoch=40.0, epoch_unix_ms=1_700_000_000_000, monotonic=lambda: now[0])
    events: list[ev.Event] = []
    inbound: SimpleQueue[Ticket] = SimpleQueue()
    inbound.put(Shutdown())
    Engine(
        FakeRunner(INFO, FAST, sleep=lambda s: None),
        FakeDetokenizer,
        EngineConfig(),
        inbound,
        lambda batch, load: None,
        events.append,
        clock,
    ).run()
    hello = events[0]
    assert isinstance(hello, ev.Hello)
    assert (hello.t, hello.epoch_unix_ms) == (10_000.0, 1_700_000_000_000)


# Prefix caching (decision 0037): 16-token blocks

LONG = tuple(range(1, 41))  # two full blocks and eight tokens


def _finished(ran: Ran, rid: str) -> Finished:
    last = _ends_once(ran.outputs[rid])
    assert isinstance(last, Finished)
    return last


def test_a_repeated_prompt_reports_its_cached_tokens() -> None:
    ran = _run([_submit(rid="r1-0", prompt=LONG), _submit(rid="r1-1", prompt=LONG)])
    assert [_finished(ran, f"r1-{i}").cached_tokens for i in range(2)] == [0, 32]
    prefills = [e.tokens for e in ran.events if isinstance(e, ev.Step) and e.kind == "prefill"]
    assert prefills == [40, 8]
    admitted = [e.cached_tokens for e in ran.events if isinstance(e, ev.ReqAdmitted)]
    assert admitted == [0, 32]
    assert ran.report().problems == []


def test_with_the_cache_off_nothing_is_cached() -> None:
    config = EngineConfig(prefix_cache=False)
    ran = _run([_submit(rid="r1-0", prompt=LONG), _submit(rid="r1-1", prompt=LONG)], config=config)
    assert [_finished(ran, f"r1-{i}").cached_tokens for i in range(2)] == [0, 0]


def test_a_failed_prefill_caches_nothing() -> None:
    calls = 0

    def fail_first_step(seconds: float) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("the GPU fell over")

    runner = FakeRunner(INFO, FAST, sleep=fail_first_step)
    ran = _run([_submit(rid="r1-0", prompt=LONG), _submit(rid="r1-1", prompt=LONG)], runner=runner)
    assert isinstance(_ends_once(ran.outputs["r1-0"]), Failed)
    assert _finished(ran, "r1-1").cached_tokens == 0


def _ignore(*args: object) -> None:
    pass


def test_the_cache_needs_a_runner_that_serves_prefix_hits() -> None:
    runner = FakeRunner(dataclasses.replace(INFO, prefix_caching=False), FAST)
    with pytest.raises(ValueError, match="prefix_caching"):
        Engine(runner, FakeDetokenizer, EngineConfig(), SimpleQueue(), _ignore, _ignore)
    ran = _run([_submit(prompt=LONG)], runner=runner, config=EngineConfig(prefix_cache=False))
    assert _finished(ran, "r1-0").cached_tokens == 0


# --- preemption (decision 0038) ---------------------------------------------------

POOL_INFO = dataclasses.replace(INFO, kv_bytes_per_token=1)  # 16 blocks of 16 per 256 bytes


def test_a_pool_too_small_for_the_batch_preempts_and_every_reply_is_as_it_would_be_alone() -> None:
    submits = [_submit(rid=f"r1-{i}", prompt=(i + 1, 2), max_tokens=100) for i in range(4)]
    small = _run(
        list(submits),
        runner=FakeRunner(POOL_INFO, FAST, sleep=lambda s: None),
        config=EngineConfig(max_num_seqs=4, kv_pool_bytes=256),
    )
    alone = _run(list(submits), config=EngineConfig(max_num_seqs=1))
    preempted = [e for e in small.events if isinstance(e, ev.ReqPreempted)]
    assert len(preempted) > 0
    for i in range(4):
        assert isinstance(_ends_once(small.outputs[f"r1-{i}"]), Finished)
        assert small.text(f"r1-{i}") == alone.text(f"r1-{i}")
    assert small.runner.adds == small.runner.releases == 4 + len(preempted)
    assert small.runner.live == set()
    assert small.report().problems == []


def test_an_abort_of_a_preempted_request_fails_it_without_releasing_it_again() -> None:
    submits = [_submit(rid=f"r1-{i}", prompt=(i + 1, 2), max_tokens=100) for i in range(4)]
    aborted = False

    def abort_the_first_preempted(
        batch: Sequence[tuple[str, Output]], inbound: "SimpleQueue[Ticket]"
    ) -> None:
        nonlocal aborted
        victims = [e.rid for e in ran_events if isinstance(e, ev.ReqPreempted)]
        if victims and not aborted:
            aborted = True
            inbound.put(Abort(victims[0]))
        ends = [o for outs in outputs.values() for o in outs if isinstance(o, Finished | Failed)]
        if len(ends) + sum(isinstance(o, Finished | Failed) for _, o in batch) == 4:
            inbound.put(Shutdown())

    ran_events: list[ev.Event] = []
    outputs: dict[str, list[Output]] = {}
    recording = RecordingRunner(FakeRunner(POOL_INFO, FAST, sleep=lambda s: None))
    inbound: SimpleQueue[Ticket] = SimpleQueue()
    for ticket in submits:
        inbound.put(ticket)

    def deliver(batch: Sequence[tuple[str, Output]], load: Load) -> None:
        abort_the_first_preempted(batch, inbound)
        for rid, out in batch:
            outputs.setdefault(rid, []).append(out)

    config = EngineConfig(max_num_seqs=4, kv_pool_bytes=256)
    Engine(recording, FakeDetokenizer, config, inbound, deliver, ran_events.append).run()
    victim = next(e.rid for e in ran_events if isinstance(e, ev.ReqPreempted))
    assert outputs[victim][-1] == Failed("client_disconnect")
    after = [e.type for e in ran_events if getattr(e, "rid", None) == victim][-2:]
    assert after == ["req.preempted", "req.aborted"]  # aborted while it waited
    assert recording.adds == recording.releases
    assert recording.live == set()
    assert check_trace(frames_from(ran_events, "r1")).problems == []


def test_a_legal_request_that_fills_the_smallest_pool_finishes() -> None:
    """A pool of one ``max_model_len`` request, the smallest the engine accepts (0035)."""
    turns = 0

    def shut_down_on_end_or_after_1000_turns(
        batch: Sequence[tuple[str, Output]], inbound: "SimpleQueue[Ticket]"
    ) -> None:
        nonlocal turns
        turns += 1
        if turns == 1000 or any(isinstance(o, Finished | Failed) for _, o in batch):
            inbound.put(Shutdown())

    ran = _run(
        [_submit(prompt=tuple([1] * 255), max_tokens=1)],
        shut_down_on_end_or_after_1000_turns,
        runner=FakeRunner(POOL_INFO, FAST, sleep=lambda s: None),
        config=EngineConfig(kv_pool_bytes=INFO.max_model_len),
    )
    assert isinstance(_ends_once(ran.outputs["r1-0"]), Finished)


# --- the cache salt (decision 0039) -----------------------------------------------


def test_a_repeated_prompt_hits_only_under_its_own_salt() -> None:
    salts = ["a", "b", "a", None, None]
    ran = _run([_submit(rid=f"r1-{i}", prompt=LONG, cache_salt=s) for i, s in enumerate(salts)])
    assert [_finished(ran, f"r1-{i}").cached_tokens for i in range(5)] == [0, 0, 32, 0, 32]


def _preempting_run(probes: list[Submit]) -> Ran:
    """Two requests with salt "a" overflow a 16-block pool, so the newer is preempted.
    The pool then holds every block the victim keyed, so ``probes``, sent once both end,
    find them unless their salt keeps them out."""
    submits = [
        _submit(rid=f"r1-{i}", prompt=(i + 1, 2), max_tokens=140, cache_salt="a") for i in range(2)
    ]
    ended = 0

    def probe_after_the_two(
        batch: Sequence[tuple[str, Output]], inbound: "SimpleQueue[Ticket]"
    ) -> None:
        nonlocal ended
        before = ended
        ended += sum(isinstance(o, Finished | Failed) for _, o in batch)
        if before < 2 <= ended:
            for probe in probes:
                inbound.put(probe)
        if ended == 2 + len(probes):
            inbound.put(Shutdown())

    return _run(
        list(submits),
        probe_after_the_two,
        runner=FakeRunner(POOL_INFO, FAST, sleep=lambda s: None),
        config=EngineConfig(max_num_seqs=2, kv_pool_bytes=256),
    )


def test_a_preempted_requests_decode_blocks_hit_only_under_its_salt() -> None:
    """The prompts are two tokens, so every hit is a block that decode filled (0038)."""
    first = _preempting_run([])
    victim = next(e.rid for e in first.events if isinstance(e, ev.ReqPreempted))
    sampled = tokens_by_rid(first.events, first.runner.steps)[victim]
    context = (int(victim[-1]) + 1, 2, *sampled[:31])  # two full blocks and one token
    probes = [
        _submit(rid=f"r1-{2 + i}", prompt=context, max_tokens=1, cache_salt=salt)
        for i, salt in enumerate(["b", None, "a"])
    ]
    ran = _preempting_run(probes)
    assert next(e.rid for e in ran.events if isinstance(e, ev.ReqPreempted)) == victim
    # The "a" probe runs last, so its two blocks were Cached for the other two probes.
    assert [_finished(ran, p.rid).cached_tokens for p in probes] == [0, 0, 32]


def test_the_cache_salt_is_in_no_telemetry_event() -> None:
    ran = _run([_submit(prompt=LONG, cache_salt="s3cret-salt")])
    assert _finished(ran, "r1-0").cached_tokens == 0
    assert ran.events
    assert not [e for e in ran.events if "s3cret-salt" in e.model_dump_json()]


@pytest.mark.parametrize(("salt", "joins_while_running"), [("a", True), ("b", False)])
def test_a_head_counts_hits_on_running_blocks_only_under_its_own_salt(
    salt: str, joins_while_running: bool
) -> None:
    """16 blocks; the running request holds 11. The head needs 11 + 2 spare without hits,
    and only 1 + 2 when it shares the running request's 10 full blocks (0038's admission)."""
    prompt = tuple(i % 49 + 1 for i in range(161))
    ran = _run(
        [
            _submit(rid="r1-0", prompt=prompt, max_tokens=30, cache_salt="a"),
            _submit(rid="r1-1", prompt=prompt, max_tokens=1, cache_salt=salt),
        ],
        runner=FakeRunner(POOL_INFO, FAST, sleep=lambda s: None),
        config=EngineConfig(max_num_seqs=2, kv_pool_bytes=256),
    )
    order = [
        (type(e).__name__, e.rid)
        for e in ran.events
        if isinstance(e, ev.ReqAdmitted | ev.ReqFinished)
    ]
    joined = order.index(("ReqAdmitted", "r1-1")) < order.index(("ReqFinished", "r1-0"))
    assert joined is joins_while_running


# --- constraints (decision 0049) ---------------------------------------------------

SCRIPT = (7, 3, 9, 3)


def test_a_constrained_request_samples_only_what_its_constraint_allows() -> None:
    script = Script(INFO.vocab_size, SCRIPT, end=0)
    ran = _run(
        [
            _submit(rid="r1-0", max_tokens=20, constraint=script),
            _submit(rid="r1-1", max_tokens=20, sampling=_seeded(1)),
        ]
    )
    unconstrained = _run(
        [
            _submit(rid="r1-0", max_tokens=20),
            _submit(rid="r1-1", max_tokens=20, sampling=_seeded(1)),
        ]
    )
    last = _finished(ran, "r1-0")
    assert last == Finished(
        text="",
        reason="stop",
        prompt_tokens=2,
        completion_tokens=5,
        cached_tokens=0,
        phases=last.phases,
    )
    assert ran.text("r1-0") == " t7 t3 t9 t3"
    assert script.accepted == list(SCRIPT)  # the end token finishes it and is not accepted
    assert ran.text("r1-1") == unconstrained.text("r1-1")
    assert ran.report().problems == []


def test_a_preempted_constrained_request_goes_on_with_its_constraint() -> None:
    long = tuple(1 + i % 45 for i in range(90))
    scripts = [Script(POOL_INFO.vocab_size, long, end=0) for _ in range(4)]
    ran = _run(
        [
            _submit(rid=f"r1-{i}", prompt=(i + 1, 2), max_tokens=100, constraint=scripts[i])
            for i in range(4)
        ],
        runner=FakeRunner(POOL_INFO, FAST, sleep=lambda s: None),
        config=EngineConfig(max_num_seqs=4, kv_pool_bytes=256),
    )
    preempted = {e.rid for e in ran.events if isinstance(e, ev.ReqPreempted)}
    assert preempted
    for i in range(4):
        assert isinstance(_ends_once(ran.outputs[f"r1-{i}"]), Finished)
        assert ran.text(f"r1-{i}") == "".join(f" t{t}" for t in long)
        assert scripts[i].accepted == list(long)
    assert ran.report().problems == []


@pytest.mark.parametrize("n", [2, 5], ids=["accept", "allowed"])
def test_a_failed_constraint_ends_only_its_request_with_an_error(n: int) -> None:
    ran = _run(
        [
            _submit(
                rid="r1-0", max_tokens=20, constraint=FailsOnCall(INFO.vocab_size, SCRIPT, 0, n)
            ),
            _submit(rid="r1-1", max_tokens=6),
        ]
    )
    assert _ends_once(ran.outputs["r1-0"]) == Failed("error")
    assert isinstance(_ends_once(ran.outputs["r1-1"]), Finished)
    aborted = [e for e in ran.events if isinstance(e, ev.ReqAborted)]
    assert [(e.rid, e.reason) for e in aborted] == [("r1-0", "error")]
    assert ran.runner.adds == ran.runner.releases == 2
    assert ran.runner.live == set()
    assert ran.report().problems == []


def test_a_constraint_that_fails_at_once_ends_its_request_before_the_runner_sees_it() -> None:
    ran = _run(
        [
            _submit(rid="r1-0", constraint=FailsOnCall(INFO.vocab_size, SCRIPT, 0, 1)),
            _submit(rid="r1-1"),
        ]
    )
    assert _ends_once(ran.outputs["r1-0"]) == Failed("error")
    assert isinstance(_ends_once(ran.outputs["r1-1"]), Finished)
    assert ran.runner.adds == ran.runner.releases == 1
    assert ran.report().problems == []


@pytest.mark.parametrize("value", [0, ev.MAX_OWNERS + 1, True, 2.0, None])
def test_set_limits_refuses_a_malformed_max_num_seqs(value: Any) -> None:
    with pytest.raises(ValueError, match="max_num_seqs"):
        SetLimits(max_num_seqs=value)


def test_set_limits_applies_before_the_next_step_and_is_reported() -> None:
    tickets: list[Ticket] = [SetLimits(max_num_seqs=2), _submit(rid="r1-0"), _submit(rid="r1-1")]
    ran = _run(tickets, config=EngineConfig(max_num_seqs=1))
    changed = [e for e in ran.events if isinstance(e, ev.LimitsChanged)]
    hello = ran.events[0]
    assert isinstance(hello, ev.Hello)
    assert [c.limits for c in changed] == [hello.limits.model_copy(update={"max_num_seqs": 2})]
    assert max(len(e.rids) for e in ran.events if isinstance(e, ev.Step)) == 2
    assert ran.report().ok, ran.report().problems


# --- phase times for tracing (decision 0052) ------------------------------------------


_Lifecycle = ev.ReqArrived | ev.ReqAdmitted | ev.ReqFirstToken | ev.ReqFinished


def _first(events: list[ev.Event], kind: type[_Lifecycle], rid: str) -> float:
    return next(e.t for e in events if isinstance(e, kind) and e.rid == rid)


def test_finished_carries_the_phase_times_its_events_report() -> None:
    submits = [_submit(rid=f"r1-{i}", prompt=(i + 1, 2), max_tokens=100) for i in range(4)]
    ran = _run(
        list(submits),
        runner=FakeRunner(POOL_INFO, FAST, sleep=lambda s: None),
        config=EngineConfig(max_num_seqs=4, kv_pool_bytes=256),
        clock=_ticking(0.5),
    )
    preempted = [e.rid for e in ran.events if isinstance(e, ev.ReqPreempted)]
    assert preempted
    for i in range(4):
        rid = f"r1-{i}"
        phases = _finished(ran, rid).phases
        assert phases.arrived_ms == _first(ran.events, ev.ReqArrived, rid)
        assert phases.admitted_ms == _first(ran.events, ev.ReqAdmitted, rid)
        assert phases.first_token_ms == _first(ran.events, ev.ReqFirstToken, rid)
        assert phases.finished_ms == _first(ran.events, ev.ReqFinished, rid)
        assert phases.arrived_ms < phases.admitted_ms < phases.first_token_ms
        assert phases.first_token_ms < phases.finished_ms
        assert phases.preemptions == preempted.count(rid)
