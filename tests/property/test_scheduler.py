"""Q2 for E6 (decisions 0020, 0035 and 0038): over random arrivals, aborts and limits, the
engine on ``FakeRunner`` ends every request, admits first come first served within
``max_num_seqs``, the padded KV slot budget and the block pool, and leaks nothing. Prompts of
one variant share prefixes, and each script runs with the prefix cache on and off: the outputs
are the same, and no sequence writes a block another holds (decision 0037). A pool too small
for the batch preempts, and every reply that ran to its end is the one an ample pool gives."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from queue import SimpleQueue

from hypothesis import given, settings
from hypothesis import strategies as st

from ullm.core.engine import (
    Abort,
    Engine,
    EngineConfig,
    Failed,
    Finished,
    Load,
    Output,
    Shutdown,
    Submit,
    Ticket,
)
from ullm.core.request import Phases
from ullm.runner.base import (
    BlockId,
    DecodePlan,
    PrefillPlan,
    RunnerInfo,
    SamplingParams,
    SeqId,
    StepPlan,
    StepResult,
)
from ullm.runner.fake_runner import FakeDetokenizer, FakeRunner, Latency
from ullm.telemetry import events as ev
from ullm.telemetry.check import check_trace
from ullm.telemetry.trace import frames_from

INFO = RunnerInfo(
    model_id="fake",
    vocab_size=50,
    eos_token_ids=frozenset({0}),
    max_model_len=256,
    kv_bytes_per_token=1,
)
MIN_BLOCKS = INFO.max_model_len // INFO.block_size  # one request of max_model_len
FAST = Latency(
    prefill_base_ms=1.0, prefill_per_token_ms=0.1, decode_base_ms=2.0, decode_per_row_ms=0.5
)
GREEDY = SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=None)


@dataclass(frozen=True)
class New:
    prompt_len: int
    max_tokens: int
    variant: int  # prompts of one variant share their prefix


@dataclass(frozen=True)
class Cancel:
    pick: int  # of the requests submitted so far, modulo their number


Action = New | Cancel


@st.composite
def _new(draw: st.DrawFn) -> New:
    prompt_len = draw(st.integers(1, INFO.max_model_len - 1))
    max_tokens = draw(st.integers(1, min(64, INFO.max_model_len - prompt_len)))
    return New(prompt_len, max_tokens, draw(st.integers(0, 2)))


ACTIONS = st.one_of(_new(), _new(), st.builds(Cancel, st.integers(0, 1 << 16)))
TURNS = st.lists(st.lists(ACTIONS, max_size=4), min_size=1, max_size=24)


@dataclass
class Checked:
    """``FakeRunner``, checking the limits on every step. Seq ``i`` is the ``i``-th arrival,
    because the engine numbers requests as they arrive."""

    config: EngineConfig
    num_blocks: int
    arrivals: list[ev.ReqArrived]
    inner: FakeRunner = field(default_factory=lambda: FakeRunner(INFO, FAST, lambda s: None))
    written: dict[SeqId, int] = field(default_factory=dict)  # KV slots per held sequence
    tables: dict[SeqId, tuple[BlockId, ...]] = field(default_factory=dict)  # the last planned
    adds: int = 0
    releases: int = 0
    violations: list[str] = field(default_factory=list)

    def info(self) -> RunnerInfo:
        return INFO

    def add(self, seq: SeqId, sampling: SamplingParams) -> None:
        self.inner.add(seq, sampling)
        self.adds += 1
        self.written[seq] = 0

    def release(self, seq: SeqId, freed: tuple[BlockId, ...]) -> None:
        self.inner.release(seq, freed)
        self.releases += 1
        del self.written[seq]
        table = self.tables.pop(seq, ())
        others = {b for t in self.tables.values() for b in t}
        exact = not self.config.prefix_cache and sorted(freed) != sorted(table)
        if exact or not set(freed) <= set(table) - others:
            self.violations.append(f"seq {seq} freed {freed}, its table was {table}")

    def execute(self, plan: StepPlan) -> StepResult:
        """Records a broken limit instead of raising: the engine fails a step that raises."""
        rows = len(self.written)
        reservation = max(
            self.arrivals[s].prompt_tokens + self.arrivals[s].max_tokens for s in self.written
        )
        if rows > self.config.max_num_seqs:
            self.violations.append(f"{rows} rows held, max_num_seqs {self.config.max_num_seqs}")
        if rows * reservation > self.config.max_kv_slots:
            self.violations.append(f"{rows} rows x reservation {reservation} reserved")
        match plan:
            case PrefillPlan(seq=seq, token_ids=token_ids, start=start, blocks=blocks):
                if start and not self.config.prefix_cache:
                    self.violations.append(f"seq {seq} hit the cache with it off")
                self.written[seq] = start + len(token_ids)
                self.tables[seq] = blocks
                writes = {seq: blocks[start // INFO.block_size :]}
            case DecodePlan(seqs=seqs, blocks=blocks):
                self.tables.update(zip(seqs, blocks, strict=True))
                if sorted(seqs) != sorted(self.written):
                    self.violations.append(f"decode of {seqs}, held {sorted(self.written)}")
                writes = {s: (self.tables[s][self.written[s] // INFO.block_size],) for s in seqs}
                for s in seqs:
                    self.written[s] += 1
        held = {b for table in self.tables.values() for b in table}
        if len(held) > self.num_blocks or any(not 0 <= b < self.num_blocks for b in held):
            self.violations.append(f"blocks {sorted(held)} held, the pool has {self.num_blocks}")
        for seq, written in writes.items():
            others = {b for s, table in self.tables.items() if s != seq for b in table}
            if others & set(written):
                self.violations.append(f"seq {seq} writes a block another holds: {self.tables}")
        if rows * max(self.written.values()) > self.config.max_kv_slots:
            self.violations.append(f"{rows} rows x {max(self.written.values())} slots written")
        return self.inner.execute(plan)


@dataclass
class Script:
    """Feeds one turn of tickets per engine loop turn, then shuts down once all have ended."""

    turns: list[list[Action]]
    submitted: list[Submit] = field(default_factory=list)
    cancelled: set[str] = field(default_factory=set)
    outputs: dict[str, list[Output]] = field(default_factory=dict)
    turns_left: int = 20_000  # an engine that admits nobody fails the check instead of spinning

    def feed(self, inbound: "SimpleQueue[Ticket]") -> None:
        while self.turns:
            tickets = [t for a in self.turns.pop(0) if (t := self._ticket(a)) is not None]
            for ticket in tickets:
                inbound.put(ticket)
            if tickets or not self._idle():
                return
        if self._idle():
            inbound.put(Shutdown())

    def deliver(
        self, batch: Sequence[tuple[str, Output]], load: Load, inbound: "SimpleQueue[Ticket]"
    ) -> None:
        for rid, out in batch:
            self.outputs.setdefault(rid, []).append(out)
        self.turns_left -= 1
        if self.turns_left == 0:
            inbound.put(Shutdown())
        self.feed(inbound)

    def _ticket(self, action: Action) -> Ticket | None:
        match action:
            case New(prompt_len=n, max_tokens=m, variant=v):
                submit = Submit(
                    rid=f"r1-{len(self.submitted)}",
                    prompt=tuple(1 + (i + v) % (INFO.vocab_size - 1) for i in range(n)),
                    sampling=GREEDY,
                    max_tokens=m,
                    stop=(),
                )
                self.submitted.append(submit)
                return submit
            case Cancel(pick=pick):
                if not self.submitted:
                    return None
                rid = self.submitted[pick % len(self.submitted)].rid
                self.cancelled.add(rid)
                return Abort(rid)

    def _idle(self) -> bool:
        ended = sum(isinstance(o[-1], Finished | Failed) for o in self.outputs.values())
        return ended == len(self.submitted)


def _admitted_first_come_first_served(events: list[ev.Event]) -> None:
    """At each admission, every earlier arrival is running or has ended: a preempted request
    waits at the front, so nobody behind it is admitted first (decision 0038)."""
    order: list[str] = []
    settled: set[str] = set()
    for e in events:
        match e:
            case ev.ReqArrived(rid=rid):
                order.append(rid)
            case ev.ReqAdmitted(rid=rid):
                earlier = order[: order.index(rid)]
                assert settled.issuperset(earlier), f"{rid} skipped ahead"
                settled.add(rid)
            case ev.ReqPreempted(rid=rid):
                settled.discard(rid)
            case ev.ReqAborted(rid=rid) | ev.ReqFinished(rid=rid):
                settled.add(rid)


@dataclass
class Ran:
    runner: Checked
    script: Script
    events: list[ev.Event]
    loads: list[Load]


def _run(config: EngineConfig, num_blocks: int, turns: list[list[Action]]) -> Ran:
    events: list[ev.Event] = []
    arrivals: list[ev.ReqArrived] = []

    def emit(e: ev.Event) -> None:
        events.append(e)
        if isinstance(e, ev.ReqArrived):
            arrivals.append(e)

    runner = Checked(config, num_blocks, arrivals)
    script = Script([list(turn) for turn in turns])
    inbound: SimpleQueue[Ticket] = SimpleQueue()
    script.feed(inbound)
    loads: list[Load] = []

    def deliver(batch: Sequence[tuple[str, Output]], load: Load) -> None:
        loads.append(load)
        script.deliver(batch, load, inbound)

    Engine(runner, FakeDetokenizer, config, inbound, deliver, emit).run()
    return Ran(runner, script, events, loads)


def _check(ran: Ran) -> None:
    runner, script, events, loads = ran.runner, ran.script, ran.events, ran.loads
    assert runner.violations == []
    for submit in script.submitted:
        *deltas, last = script.outputs[submit.rid]
        assert not any(isinstance(o, Finished | Failed) for o in deltas)
        if submit.rid in script.cancelled:
            assert isinstance(last, Finished) or last == Failed("client_disconnect")
        else:
            assert isinstance(last, Finished)
            assert last.completion_tokens == submit.max_tokens  # FakeRunner never samples EOS
    _admitted_first_come_first_served(events)
    assert runner.adds == runner.releases
    assert runner.written == {}
    assert (loads[-1].waiting, loads[-1].running) == (0, 0)
    kv = loads[-1].kv
    assert kv.free + kv.cached == kv.num_blocks
    assert check_trace(frames_from(events, "r1")).problems == []


@settings(deadline=None)
@given(
    max_num_seqs=st.integers(1, 8),
    max_kv_slots=st.integers(INFO.max_model_len, 4 * INFO.max_model_len),
    num_blocks=st.integers(MIN_BLOCKS, 4 * MIN_BLOCKS),
    turns=TURNS,
)
def test_every_request_ends_first_come_first_served_within_the_limits(
    max_num_seqs: int, max_kv_slots: int, num_blocks: int, turns: list[list[Action]]
) -> None:
    on, off = (
        _run(
            EngineConfig(
                max_num_seqs=max_num_seqs,
                max_kv_slots=max_kv_slots,
                kv_pool_bytes=num_blocks * INFO.block_size,  # one byte a token
                prefix_cache=cache,
            ),
            num_blocks,
            turns,
        )
        for cache in (True, False)
    )
    _check(on)
    _check(off)
    assert off.loads[-1].kv.cached == 0
    _same_replies(on.script, off.script)
    ample = _run(
        EngineConfig(max_num_seqs=max_num_seqs, max_kv_slots=max_kv_slots), POOL_BLOCKS, turns
    )
    _same_replies(on.script, ample.script)


POOL_BLOCKS = -(-EngineConfig().max_kv_slots // INFO.block_size)  # the default pool: ample


def _same_replies(a: Script, b: Script) -> None:
    """Prefix hits count as room at admission, and a small pool preempts, so the two runs
    can take different steps and a cancel can land at another token (decision 0038). Every
    reply that was not cancelled is the same; a cancelled one is a prefix of the other."""
    ours, theirs = _uncached(a.outputs), _uncached(b.outputs)
    assert ours.keys() == theirs.keys()
    for rid in ours:
        if rid not in a.cancelled:
            assert ours[rid] == theirs[rid], rid
            continue
        x, y = (_text(ours[rid]), _text(theirs[rid]))
        assert x.startswith(y) or y.startswith(x), rid


def _text(outputs: list[Output]) -> str:
    return "".join(o.text for o in outputs if not isinstance(o, Failed))


_NO_TIMES = Phases(0.0, 0.0, 0.0, 0.0, 0)  # times differ between runs; replies must not


def _uncached(outputs: dict[str, list[Output]]) -> dict[str, list[Output]]:
    return {
        rid: [
            replace(o, cached_tokens=0, phases=_NO_TIMES) if isinstance(o, Finished) else o
            for o in out
        ]
        for rid, out in outputs.items()
    }


def _cached(ran: Ran) -> int:
    return sum(e.cached_tokens for e in ran.events if isinstance(e, ev.ReqAdmitted))


def test_the_property_sees_prefix_hits() -> None:
    """Guards the strategy: a repeated variant hits, so the comparison above is not vacuous."""
    turns: list[list[Action]] = [[New(40, 4, 0)], [New(40, 4, 0)]]
    config = EngineConfig(kv_pool_bytes=MIN_BLOCKS * INFO.block_size)
    assert _cached(_run(config, MIN_BLOCKS, turns)) == 32


def _preemptions(ran: Ran) -> int:
    return sum(isinstance(e, ev.ReqPreempted) for e in ran.events)


def test_the_property_sees_preemptions() -> None:
    """Guards the strategy: four rows that outgrow the smallest pool preempt."""
    turns: list[list[Action]] = [[New(1, 64, v % 3) for v in range(8)]]
    config = EngineConfig(max_num_seqs=8, kv_pool_bytes=MIN_BLOCKS * INFO.block_size)
    ran = _run(config, MIN_BLOCKS, turns)
    _check(ran)
    assert _preemptions(ran) > 0
