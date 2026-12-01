"""Decision 0052 item 3: the MCP server's fold of the telemetry stream into requests."""

from ullm.mcp.requests import RECENT, Requests
from ullm.telemetry import events as ev

LIMITS = ev.Limits(max_num_seqs=4, max_prefill_tokens=64, max_model_len=64)


def hello(t: float = 0.0, replica: str = "r1") -> ev.Hello:
    return ev.Hello(
        t=t,
        replica=replica,
        model="fake",
        source="engine",
        version="0",
        commit=None,
        epoch_unix_ms=0,
        limits=LIMITS,
        kv=ev.KvInfo(block_size=16, num_blocks=8, capacity_tokens=128),
        machine=None,
    )


def arrived(t: float, rid: str) -> ev.ReqArrived:
    return ev.ReqArrived(t=t, rid=rid, prompt_tokens=7, max_tokens=4)


def admitted(t: float, rid: str) -> ev.ReqAdmitted:
    return ev.ReqAdmitted(t=t, rid=rid, queue_ms=1)


def finished(t: float, rid: str) -> ev.ReqFinished:
    return ev.ReqFinished(
        t=t,
        rid=rid,
        reason="stop",
        usage=ev.TokenUsage(prompt_tokens=7, completion_tokens=3, cached_tokens=0),
        timings=ev.Timings(queue_ms=1, ttft_ms=2, tpot_ms=1, e2e_ms=t),
    )


def frame(tag: str, t: float, *events: ev.Event) -> ev.Frame:
    return ev.Frame(replica=tag, seq=0, t=t, events=list(events))


def test_a_request_is_waiting_then_running_then_recent() -> None:
    r = Requests()
    r.fold(frame("a", 1, hello(), arrived(1, "x")))
    assert [(q.rid, q.state, q.age_ms) for q in r.active()] == [("x", "waiting", 0)]
    r.fold(frame("a", 5, admitted(4, "x")))
    assert [(q.rid, q.state, q.age_ms) for q in r.active()] == [("x", "running", 4)]
    r.fold(frame("a", 9, finished(9, "x")))
    assert r.active() == []
    [ended] = r.recent(10)
    assert (ended.rid, ended.replica, ended.reason, ended.completion_tokens) == (
        "x",
        "a",
        "stop",
        3,
    )
    assert ended.e2e_ms == 9


def test_a_preempted_request_waits_again_and_an_aborted_one_is_recent() -> None:
    r = Requests()
    r.fold(frame("a", 2, hello(), arrived(1, "x"), admitted(2, "x")))
    r.fold(frame("a", 3, ev.ReqPreempted(t=3, rid="x", completion_tokens=1, blocks_freed=1)))
    assert [q.state for q in r.active()] == ["waiting"]
    r.fold(
        frame("a", 4, ev.ReqAborted(t=4, rid="x", reason="client_disconnect", completion_tokens=1))
    )
    [ended] = r.recent(10)
    assert (ended.reason, ended.completion_tokens, ended.e2e_ms) == ("client_disconnect", 1, None)


def test_replicas_with_the_same_rids_stay_apart() -> None:
    r = Requests()
    r.fold(frame("a", 1, hello(), arrived(1, "r1-0")))
    r.fold(frame("b", 1, hello(), arrived(1, "r1-0")))
    r.fold(frame("a", 2, admitted(2, "r1-0")))
    assert sorted((q.replica, q.state) for q in r.active()) == [("a", "running"), ("b", "waiting")]


def test_a_new_hello_forgets_only_that_replicas_open_requests() -> None:
    r = Requests()
    r.fold(frame("a", 1, hello(), arrived(1, "x")))
    r.fold(frame("b", 1, hello(), arrived(1, "y")))
    r.fold(frame("a", 2, hello(2)))
    assert [q.rid for q in r.active()] == ["y"]


def test_recent_keeps_the_newest_and_lists_them_newest_first() -> None:
    r = Requests()
    r.fold(frame("a", 0, hello()))
    for i in range(RECENT + 5):
        r.fold(frame("a", i, arrived(i, f"q{i}"), admitted(i, f"q{i}"), finished(i, f"q{i}")))
    assert len(r.recent(RECENT + 5)) == RECENT
    assert [q.rid for q in r.recent(2)] == [f"q{RECENT + 4}", f"q{RECENT + 3}"]


def test_events_for_a_request_never_seen_arriving_are_ignored() -> None:
    r = Requests()
    r.fold(frame("a", 2, hello(), admitted(1, "x"), finished(2, "x")))
    assert (r.active(), r.recent(10)) == ([], [])


def test_each_replicas_newest_hello_is_kept() -> None:
    r = Requests()
    assert r.hellos() == {}
    r.fold(frame("a", 0, hello()))
    r.fold(frame("b", 0, hello(replica="r2")))
    r.fold(frame("a", 2, hello(2)))
    assert r.hellos() == {"a": hello(2), "b": hello(replica="r2")}


def test_a_limits_event_updates_the_kept_hello() -> None:
    r = Requests()
    raised = LIMITS.model_copy(update={"max_num_seqs": 8})
    r.fold(frame("a", 1, ev.LimitsChanged(t=1, limits=raised)))  # before any hello: ignored
    assert r.hellos() == {}
    r.fold(frame("a", 2, hello(), ev.LimitsChanged(t=2, limits=raised)))
    assert r.hellos()["a"].limits == raised
