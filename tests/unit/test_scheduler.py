"""E6 (decisions 0010, 0020, 0035 and 0038): FCFS admission within ``max_num_seqs``, the padded
KV slot budget and the block pool, one prefill per step, else one decode of every running
request, after preempting the newest rows the pool cannot hold."""

import pytest

from ullm.core.block_manager import OutOfBlocks
from ullm.core.engine import Submit
from ullm.core.request import Request, RequestState
from ullm.core.scheduler import Scheduled, Scheduler
from ullm.core.stop import StopCheck
from ullm.runner.base import DecodePlan, PrefillPlan, SamplingParams
from ullm.runner.fake_runner import FakeDetokenizer
from ullm.telemetry import events as ev

GREEDY = SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=None)


BIG = 1 << 20  # a slot budget that never binds
POOL = 1 << 12  # blocks: a pool that never binds in these tests


def _scheduler(
    max_num_seqs: int = 1,
    max_kv_slots: int = BIG,
    num_blocks: int = POOL,
    prefix_cache: bool = True,
) -> Scheduler:
    return Scheduler(
        max_num_seqs=max_num_seqs,
        max_kv_slots=max_kv_slots,
        block_size=4,
        num_blocks=num_blocks,
        prefix_cache=prefix_cache,
    )


def _request(
    seq: int,
    events: list[ev.Event] | None = None,
    prompt_len: int = 2,
    max_tokens: int = 8,
    prompt: tuple[int, ...] | None = None,
) -> Request:
    """Reserves ``prompt_len + max_tokens`` slots. No two seqs' prompts share a first block."""
    prompt = prompt or (seq, *([1] * (prompt_len - 1)))
    ticket = Submit(rid=f"r1-{seq}", prompt=prompt, sampling=GREEDY, max_tokens=max_tokens, stop=())
    stop = StopCheck(FakeDetokenizer(), frozenset(), max_tokens, ())
    sink = events if events is not None else []
    return Request(ticket, seq=seq, stop=stop, emit=sink.append, t=0.0)


def test_nothing_to_do_gives_none() -> None:
    assert _scheduler().schedule(0.0) is None


def test_the_oldest_waiting_request_is_admitted_and_prefilled_first() -> None:
    scheduler = _scheduler()
    a, b = _request(0), _request(1)
    scheduler.add(a)
    scheduler.add(b)
    step = scheduler.schedule(1.0)
    assert step is not None
    assert step.admitted is a
    assert step.rows == (a,)
    assert step.plan == PrefillPlan(seq=0, token_ids=(0, 1), start=0, blocks=(0,))
    assert a.state is RequestState.PREFILLING
    assert b.state is RequestState.WAITING
    assert (scheduler.waiting, scheduler.running) == (1, 1)


def test_a_running_request_decodes_while_the_next_waits_for_room() -> None:
    scheduler = _scheduler()
    a, b = _request(0), _request(1)
    scheduler.add(a)
    scheduler.add(b)
    scheduler.schedule(1.0)
    a.append(5, 2.0)
    step = scheduler.schedule(3.0)
    assert step is not None
    assert step.admitted is None
    assert step.rows == (a,)
    assert step.plan == DecodePlan(seqs=(0,), token_ids=(5,), blocks=((0,),))
    assert b.state is RequestState.WAITING


def test_removing_the_running_request_admits_the_next() -> None:
    scheduler = _scheduler()
    a, b = _request(0), _request(1)
    scheduler.add(a)
    scheduler.add(b)
    scheduler.schedule(1.0)
    scheduler.remove(a)
    step = scheduler.schedule(2.0)
    assert step is not None
    assert step.admitted is b
    assert (scheduler.waiting, scheduler.running) == (0, 1)


def test_a_removed_waiting_request_is_never_admitted() -> None:
    scheduler = _scheduler()
    a, b, c = _request(0), _request(1), _request(2)
    for req in (a, b, c):
        scheduler.add(req)
    scheduler.remove(b)
    admitted = []
    while (step := scheduler.schedule(0.0)) is not None:
        assert step.admitted is not None
        admitted.append(step.admitted)
        scheduler.remove(step.admitted)
    assert admitted == [a, c]


def test_removing_an_unknown_request_raises() -> None:
    with pytest.raises(ValueError, match="r1-0"):
        _scheduler().remove(_request(0))


def test_admission_is_first_come_first_served() -> None:
    scheduler = _scheduler()
    reqs = [_request(i) for i in range(5)]
    for req in reqs:
        scheduler.add(req)
    order = []
    while (step := scheduler.schedule(0.0)) is not None:
        assert step.admitted is not None
        order.append(step.admitted.seq)
        scheduler.remove(step.admitted)
    assert order == [0, 1, 2, 3, 4]


def _admit_and_prefill(scheduler: Scheduler, token: int) -> Request:
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is not None
    step.admitted.append(token, 0.0)
    return step.admitted


def test_requests_join_one_per_step_up_to_max_num_seqs_then_decode_together() -> None:
    scheduler = _scheduler(max_num_seqs=2)
    a, b, c = _request(0), _request(1), _request(2)
    for req in (a, b, c):
        scheduler.add(req)
    assert _admit_and_prefill(scheduler, 5) is a
    assert _admit_and_prefill(scheduler, 6) is b
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is None
    assert step.rows == (a, b)
    assert step.plan == DecodePlan(seqs=(0, 1), token_ids=(5, 6), blocks=((0,), (1,)))
    assert c.state is RequestState.WAITING
    assert (scheduler.waiting, scheduler.running) == (1, 2)


def test_a_new_request_prefills_alone_while_the_running_ones_wait_a_step() -> None:
    scheduler = _scheduler(max_num_seqs=4)
    a, b = _request(0), _request(1)
    scheduler.add(a)
    _admit_and_prefill(scheduler, 5)
    scheduler.add(b)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is b
    assert step.rows == (b,)
    assert step.plan == PrefillPlan(seq=1, token_ids=(1, 1), start=0, blocks=(1,))


def test_the_head_waits_while_its_reservation_would_overfill_the_batch() -> None:
    scheduler = _scheduler(max_num_seqs=4, max_kv_slots=39)
    a = _request(0, prompt_len=2, max_tokens=8)  # reserves 10
    b = _request(1, prompt_len=4, max_tokens=16)  # reserves 20: 2 rows x 20 > 39
    scheduler.add(a)
    scheduler.add(b)
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is None
    assert step.rows == (a,)
    scheduler.remove(a)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is b


def test_a_batch_that_fills_the_budget_exactly_admits() -> None:
    scheduler = _scheduler(max_num_seqs=4, max_kv_slots=40)
    scheduler.add(_request(0, prompt_len=2, max_tokens=8))
    scheduler.add(_request(1, prompt_len=4, max_tokens=16))
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is not None
    assert step.admitted.seq == 1


def test_a_short_request_counts_at_the_longest_reservation_in_the_batch() -> None:
    scheduler = _scheduler(max_num_seqs=4, max_kv_slots=39)
    long = _request(0, prompt_len=4, max_tokens=16)  # reserves 20
    short = _request(1, prompt_len=1, max_tokens=1)  # reserves 2, padded to 20
    scheduler.add(long)
    scheduler.add(short)
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is None
    assert short.state is RequestState.WAITING


def test_no_request_skips_ahead_of_a_head_that_does_not_fit() -> None:
    scheduler = _scheduler(max_num_seqs=4, max_kv_slots=40)
    a = _request(0, prompt_len=2, max_tokens=8)  # reserves 10
    head = _request(1, prompt_len=10, max_tokens=20)  # reserves 30: 2 x 30 > 40
    behind = _request(2, prompt_len=1, max_tokens=1)  # reserves 2: 2 x 10 would fit
    for req in (a, head, behind):
        scheduler.add(req)
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is None
    assert (head.state, behind.state) == (RequestState.WAITING, RequestState.WAITING)


# Block tables (decision 0034)


def test_each_plan_carries_the_block_table_after_its_step() -> None:
    scheduler = _scheduler(max_num_seqs=2)
    a = _request(0, prompt_len=7)
    scheduler.add(a)
    assert _admit_and_prefill(scheduler, 5) is a
    step = scheduler.schedule(0.0)  # writes token 8 of 8: still two blocks of 4
    assert step is not None
    assert step.plan == DecodePlan(seqs=(0,), token_ids=(5,), blocks=((0, 1),))
    a.append(6, 0.0)
    step = scheduler.schedule(0.0)  # token 9 takes a third block
    assert step is not None
    assert step.plan == DecodePlan(seqs=(0,), token_ids=(6,), blocks=((0, 1, 2),))


def test_removing_a_running_request_frees_its_blocks_and_a_waiting_one_has_none() -> None:
    scheduler = _scheduler()
    a, b = _request(0, prompt_len=5), _request(1)
    scheduler.add(a)
    scheduler.add(b)
    _admit_and_prefill(scheduler, 5)
    assert scheduler.remove(b) == ()
    assert sorted(scheduler.remove(a)) == [0, 1]


# Admission by the context's blocks plus one spare block per row (decision 0038): 4-token blocks


def test_the_head_joins_while_its_blocks_and_one_spare_block_per_row_fit_the_pool() -> None:
    scheduler = _scheduler(max_num_seqs=4, num_blocks=5)
    scheduler.add(_request(0, prompt_len=2))  # 1 block and 1 spare
    scheduler.add(_request(1, prompt_len=8))  # 2 blocks and 2 spare: 4 of the 4 left
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is not None
    assert step.admitted.seq == 1


def test_the_head_waits_while_its_blocks_and_the_spare_would_overfill_the_pool() -> None:
    scheduler = _scheduler(max_num_seqs=4, num_blocks=5)
    a = _request(0, prompt_len=2)
    b = _request(1, prompt_len=9)  # 3 blocks and 2 spare: 5 of the 4 left
    scheduler.add(a)
    scheduler.add(b)
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is None
    assert b.state is RequestState.WAITING
    scheduler.remove(a)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is b


def test_admission_no_longer_reserves_the_blocks_for_max_tokens() -> None:
    """Decision 0035 reserved 3 blocks each here, 6 of a pool of 4."""
    scheduler = _scheduler(max_num_seqs=2, num_blocks=4)
    scheduler.add(_request(0, prompt_len=2, max_tokens=8))
    scheduler.add(_request(1, prompt_len=2, max_tokens=8))
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is not None


def test_no_request_skips_ahead_of_a_head_the_pool_cannot_hold() -> None:
    scheduler = _scheduler(max_num_seqs=4, num_blocks=6)
    a = _request(0, prompt_len=2)
    head = _request(1, prompt_len=13)  # 4 blocks and 2 spare: 6 of the 5 left
    behind = _request(2, prompt_len=1)  # 1 block would fit
    for req in (a, head, behind):
        scheduler.add(req)
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is None
    assert (head.state, behind.state) == (RequestState.WAITING, RequestState.WAITING)


def test_a_request_decodes_to_its_reservation_in_a_pool_that_holds_exactly_it() -> None:
    scheduler = _scheduler(num_blocks=3)
    a = _request(0, prompt_len=2, max_tokens=8)  # reserves 10 slots: 3 blocks
    scheduler.add(a)
    _admit_and_prefill(scheduler, 5)
    for _ in range(7):  # the last decode writes slot 9 of 10, in the third block
        step = scheduler.schedule(0.0)
        assert step is not None
        assert step.rows == (a,)
        a.append(6, 0.0)
    assert scheduler.kv_usage().free == 0


# Prefix caching (decision 0037): 4-token blocks

PROMPT = tuple(range(10, 20))  # two full blocks and two tokens


def _served(scheduler: Scheduler, req: Request) -> PrefillPlan:
    scheduler.add(req)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is req
    assert isinstance(step.plan, PrefillPlan)
    scheduler.prefilled(req)
    return step.plan


def test_a_repeated_prompt_prefills_only_after_its_cached_blocks() -> None:
    scheduler = _scheduler(max_num_seqs=2)
    events: list[ev.Event] = []
    first = _served(scheduler, _request(0, prompt=PROMPT))
    again = _request(1, events, prompt=PROMPT)
    plan = _served(scheduler, again)
    assert plan.start == 8
    assert plan.token_ids == PROMPT[8:]
    assert plan.blocks[:2] == first.blocks[:2]
    assert plan.blocks[2] != first.blocks[2]
    admitted = next(e for e in events if isinstance(e, ev.ReqAdmitted))
    assert admitted.cached_tokens == 8


def test_blocks_join_the_cache_only_once_their_prefill_returned() -> None:
    scheduler = _scheduler(max_num_seqs=2)
    scheduler.add(_request(0, prompt=PROMPT))
    scheduler.schedule(0.0)  # no prefilled(): the step did not return
    assert _served(scheduler, _request(1, prompt=PROMPT)).start == 0


def test_with_the_cache_off_every_prefill_starts_at_zero() -> None:
    scheduler = _scheduler(max_num_seqs=2, prefix_cache=False)
    _served(scheduler, _request(0, prompt=PROMPT))
    assert _served(scheduler, _request(1, prompt=PROMPT)).start == 0
    assert scheduler.kv_usage().cached == 0


def test_a_finished_prompt_leaves_its_full_blocks_cached_for_the_next() -> None:
    scheduler = _scheduler()
    first = _request(0, prompt=PROMPT)
    _served(scheduler, first)
    scheduler.remove(first)
    assert scheduler.kv_usage().cached == 2
    assert _served(scheduler, _request(1, prompt=PROMPT)).start == 8


# Preemption (decision 0038): 4-token blocks


def _decoded(scheduler: Scheduler, token: int = 6) -> Scheduled:
    step = scheduler.schedule(1.0)
    assert step is not None
    assert isinstance(step.plan, DecodePlan)
    for req in step.rows:
        req.append(token, 1.0)
    return step


def _two_rows_with_full_blocks(
    events: list[ev.Event], prefix_cache: bool = True
) -> tuple[Scheduler, Request, Request]:
    """Two rows of 8 tokens in a pool of 4 blocks: the next decode needs 2 more."""
    scheduler = _scheduler(max_num_seqs=2, num_blocks=4, prefix_cache=prefix_cache)
    a = _request(0, prompt_len=3, max_tokens=20)
    b = _request(1, events, prompt_len=3, max_tokens=20)
    for req in (a, b):
        scheduler.add(req)
        _admit_and_prefill(scheduler, 5)
        scheduler.prefilled(req)
    for _ in range(5):
        assert _decoded(scheduler).preempted == ()
    assert (a.kv_tokens, b.kv_tokens, scheduler.kv_usage().free) == (8, 8, 0)
    return scheduler, a, b


def test_a_decode_that_needs_more_blocks_than_the_pool_has_preempts_the_newest_row() -> None:
    events: list[ev.Event] = []
    scheduler, a, b = _two_rows_with_full_blocks(events)
    step = _decoded(scheduler)
    assert step.rows == (a,)
    assert [req for req, _ in step.preempted] == [b]
    assert b.state is RequestState.WAITING
    assert (scheduler.running, scheduler.waiting) == (1, 1)
    assert events[-1] == ev.ReqPreempted(t=1.0, rid="r1-1", completion_tokens=6, blocks_freed=2)


def test_the_victims_full_blocks_stay_cached_and_its_prefill_hits_them() -> None:
    scheduler, a, b = _two_rows_with_full_blocks([])
    assert _decoded(scheduler).preempted == ((b, ()),)  # Cached, not Free
    scheduler.remove(a)
    resumed = scheduler.schedule(2.0)
    assert resumed is not None
    assert resumed.admitted is b
    # a took one of b's two Cached blocks, its tail, so b hits the first
    assert isinstance(resumed.plan, PrefillPlan)
    assert (resumed.plan.start, resumed.plan.token_ids) == (4, b.context[4:])
    assert len(b.context) == 9


def test_with_the_cache_off_the_victims_blocks_are_free_and_its_prefill_starts_at_zero() -> None:
    scheduler, a, b = _two_rows_with_full_blocks([], prefix_cache=False)
    ((victim, freed),) = _decoded(scheduler).preempted
    assert victim is b
    assert len(freed) == 2
    scheduler.remove(a)
    resumed = scheduler.schedule(2.0)
    assert resumed is not None
    assert isinstance(resumed.plan, PrefillPlan)
    assert (resumed.plan.start, resumed.plan.token_ids) == (0, b.context)


def test_a_preempted_row_waits_ahead_of_the_requests_that_were_waiting() -> None:
    scheduler, a, b = _two_rows_with_full_blocks([])
    waiting = _request(2, prompt_len=1, max_tokens=1)
    scheduler.add(waiting)
    _decoded(scheduler)
    scheduler.remove(a)
    order = []
    while scheduler.waiting:
        step = scheduler.schedule(2.0)
        assert step is not None
        assert step.admitted is not None
        order.append(step.admitted)
        scheduler.remove(step.admitted)
    assert order == [b, waiting]


def test_the_last_row_is_never_preempted() -> None:
    scheduler = _scheduler(num_blocks=2)
    a = _request(0, prompt_len=3, max_tokens=20)
    scheduler.add(a)
    _admit_and_prefill(scheduler, 5)
    for _ in range(5):
        assert _decoded(scheduler).preempted == ()
    with pytest.raises(OutOfBlocks):
        scheduler.schedule(1.0)  # the engine refuses such a pool at startup (0035)


@pytest.mark.parametrize("prompt_len", [13, 15, 16])
def test_a_request_alone_joins_when_its_context_fills_the_pool(prompt_len: int) -> None:
    """Alone, a row never needs a spare block: no other row can take one from it."""
    scheduler = _scheduler(num_blocks=4)
    scheduler.add(_request(0, prompt_len=prompt_len, max_tokens=1))
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is not None


def test_a_raised_max_num_seqs_admits_the_next_waiting_request() -> None:
    scheduler = _scheduler(max_num_seqs=1)
    a, b = _request(0), _request(1)
    scheduler.add(a)
    scheduler.add(b)
    _admit_and_prefill(scheduler, 5)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is None
    scheduler.set_max_num_seqs(2)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is b


def test_a_lowered_max_num_seqs_preempts_nobody_and_admits_nobody_until_rows_leave() -> None:
    scheduler = _scheduler(max_num_seqs=2)
    a, b, c = _request(0), _request(1), _request(2)
    for req in (a, b, c):
        scheduler.add(req)
    _admit_and_prefill(scheduler, 5)
    _admit_and_prefill(scheduler, 6)
    scheduler.set_max_num_seqs(1)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert (step.admitted, step.rows, step.preempted) == (None, (a, b), ())
    scheduler.remove(a)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is None
    scheduler.remove(b)
    step = scheduler.schedule(0.0)
    assert step is not None
    assert step.admitted is c
