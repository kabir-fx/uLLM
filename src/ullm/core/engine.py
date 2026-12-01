"""The engine thread's loop, and the types that cross the bridge (E5, decision 0010).

Only the engine thread runs ``Engine.run``, and only it touches the runner, the
scheduler and the requests (rule 2). Tickets arrive on a ``SimpleQueue``; each
loop turn hands everything it produced to ``deliver`` in one call.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib.metadata import version
from queue import Empty, SimpleQueue
from typing import Final, Literal

from ullm.core.block_manager import KvUsage
from ullm.core.request import AbortReason, Emit, Phases, Request, RequestState
from ullm.core.scheduler import Scheduled, Scheduler
from ullm.core.stop import FinishReason, StopCheck
from ullm.runner.base import (
    Constraint,
    ConstraintFailed,
    DecodePlan,
    Detokenizer,
    PrefillPlan,
    Runner,
    RunnerInfo,
    SamplingParams,
    require_ints,
)
from ullm.telemetry import events as ev
from ullm.telemetry.bus import TelemetryClock

_log = logging.getLogger(__name__)


# C2's frame rate: a snapshot is built on the engine thread, so no more often than it shows.
SNAPSHOT_EVERY_MS: Final = 1000 / 15

# Each scheduling attempt hashes the salt again while its request waits (decision 0039).
MAX_CACHE_SALT: Final = 256


def _hashable_salt(salt: object) -> bool:
    if type(salt) is not str or not 1 <= len(salt) <= MAX_CACHE_SALT:
        return False
    try:
        salt.encode()
    except UnicodeEncodeError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class Submit:
    """API thread to engine thread: one new request. Plain data, checked when built."""

    rid: str
    prompt: tuple[int, ...]
    sampling: SamplingParams
    max_tokens: int
    stop: tuple[str, ...]
    trace: str | None = None  # W3C traceparent, carried across the thread boundary (C4)
    tenant: str | None = None  # DEC-9 hook; set from M8
    cache_salt: str | None = None  # the prefix-cache namespace; None is the shared one (0039)
    # Handed over, not shared: only the engine thread calls it after the put (0049).
    constraint: Constraint | None = None

    def __post_init__(self) -> None:
        if type(self.rid) is not str or not self.rid:
            raise ValueError(f"rid must be a non-empty str, got {self.rid!r}")
        if type(self.prompt) is not tuple or not self.prompt:
            raise ValueError(f"prompt must be a non-empty tuple, got {self.prompt!r}")
        require_ints("prompt token ids", self.prompt)
        if min(self.prompt) < 0:
            raise ValueError(f"prompt token ids must be >= 0, got {self.prompt!r}")
        if not isinstance(self.sampling, SamplingParams):
            raise ValueError(f"sampling must be SamplingParams, got {self.sampling!r}")
        if type(self.max_tokens) is not int or self.max_tokens < 1:
            raise ValueError(f"max_tokens must be an int >= 1, got {self.max_tokens!r}")
        if type(self.stop) is not tuple or not all(type(s) is str and s for s in self.stop):
            raise ValueError(f"stop must be a tuple of non-empty strings, got {self.stop!r}")
        for name in ("trace", "tenant"):
            value = getattr(self, name)
            if value is not None and type(value) is not str:
                raise ValueError(f"{name} must be a str or None, got {value!r}")
        if self.cache_salt is not None and not _hashable_salt(self.cache_salt):
            raise ValueError(
                f"cache_salt must be None or a str of 1 to {MAX_CACHE_SALT} chars that encodes"
            )
        if self.constraint is not None and not isinstance(self.constraint, Constraint):
            raise ValueError(f"constraint must be a Constraint or None, got {self.constraint!r}")


@dataclass(frozen=True, slots=True)
class Abort:
    rid: str  # the client went away


@dataclass(frozen=True, slots=True)
class SetLimits:
    """A new admission cap; the scheduler is the engine thread's, so it travels as a ticket."""

    max_num_seqs: int

    def __post_init__(self) -> None:
        n = self.max_num_seqs
        if type(n) is not int or not 1 <= n <= ev.MAX_OWNERS:
            raise ValueError(f"max_num_seqs must be an int in 1..{ev.MAX_OWNERS}, got {n!r}")


@dataclass(frozen=True, slots=True)
class Shutdown:
    pass


Ticket = Submit | Abort | SetLimits | Shutdown


@dataclass(frozen=True, slots=True)
class Delta:
    text: str  # never empty


@dataclass(frozen=True, slots=True)
class Finished:
    text: str  # the reply's last piece, possibly empty: the deltas plus this are the reply
    reason: FinishReason
    prompt_tokens: int
    completion_tokens: int
    cached_tokens: int  # prompt tokens served from the prefix cache (0037)
    phases: Phases


@dataclass(frozen=True, slots=True)
class Failed:
    reason: AbortReason


Output = Delta | Finished | Failed


@dataclass(frozen=True, slots=True)
class Load:
    waiting: int
    running: int
    kv: KvUsage


Deliver = Callable[[Sequence[tuple[str, Output]], Load], None]  # once per loop turn; never blocks


@dataclass(frozen=True, slots=True)
class EngineConfig:
    max_num_seqs: int = 16  # E6's starting value
    max_kv_slots: int = 40_960  # padded KV slots, rows x the longest reservation (0020)
    kv_pool_bytes: int | None = None  # None: a pool of max_kv_slots tokens (0035)
    prefix_cache: bool = True  # share full prompt blocks between requests (0037)
    max_in_flight: int = 64  # submitted and not yet ended; beyond it, Unavailable
    replica: str = "r1"
    source: Literal["engine", "sim"] = "engine"

    def __post_init__(self) -> None:
        for name in ("max_num_seqs", "max_kv_slots", "max_in_flight"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be an int >= 1, got {value!r}")
        if self.max_num_seqs > ev.MAX_OWNERS:
            # Each running row can own blocks alone, and kv.snapshot names at most this many.
            raise ValueError(
                f"max_num_seqs must be at most {ev.MAX_OWNERS}, got {self.max_num_seqs}"
            )
        pool = self.kv_pool_bytes
        if pool is not None and (type(pool) is not int or pool < 1):
            raise ValueError(f"kv_pool_bytes must be an int >= 1 or None, got {pool!r}")
        if type(self.prefix_cache) is not bool:
            raise ValueError(f"prefix_cache must be a bool, got {self.prefix_cache!r}")


class Engine:
    def __init__(
        self,
        runner: Runner,
        new_detokenizer: Callable[[], Detokenizer],
        config: EngineConfig,
        inbound: "SimpleQueue[Ticket]",
        deliver: Deliver,
        emit: Emit,
        clock: TelemetryClock | None = None,
    ) -> None:
        self._runner = runner
        self._info = runner.info()
        if config.max_kv_slots < self._info.max_model_len:
            # A legal request reserves up to max_model_len slots and would never be admitted.
            raise ValueError(
                f"max_kv_slots {config.max_kv_slots} is below max_model_len "
                f"{self._info.max_model_len}"
            )
        if config.prefix_cache and not self._info.prefix_caching:
            raise ValueError(
                f"prefix_cache is on, but runner {self._info.model_id} reports no prefix_caching"
            )
        self._new_detokenizer = new_detokenizer
        self._config = config
        self._inbound = inbound
        self._deliver = deliver
        self._emit = emit
        self._clock = clock or TelemetryClock.start()
        self._scheduler = Scheduler(
            config.max_num_seqs,
            config.max_kv_slots,
            self._info.block_size,
            pool_blocks(config, self._info),
            config.prefix_cache,
        )
        self._live: dict[str, Request] = {}
        self._next_seq = 0
        self._steps = 0
        self._snapshot_t = -SNAPSHOT_EVERY_MS
        self._snapshot = self._scheduler.kv_states()  # an idle pool: hello's block count shows it
        self._limits = ev.Limits(
            max_num_seqs=config.max_num_seqs,
            # One step prefills one whole prompt (DEC-7) until chunked prefill (E13).
            max_prefill_tokens=self._info.max_model_len,
            max_model_len=self._info.max_model_len,
        )

    def load(self) -> Load:
        return Load(self._scheduler.waiting, self._scheduler.running, self._scheduler.kv_usage())

    def run(self) -> None:
        """The engine thread's body. Returns after a Shutdown ticket."""
        self._emit(self._hello())
        try:
            while True:
                out: list[tuple[str, Output]] = []
                running = self._take_tickets(out)
                if running:
                    self._step(out)
                    self._emit_snapshot()
                self._deliver(out, self.load())
                if not running:
                    return
        except BaseException:
            # A bug in the core. End every request in the trace, then let the thread die.
            t = self._now()
            for req in self._live.values():
                req.abort("error", t)
            raise

    def _take_tickets(self, out: list[tuple[str, Output]]) -> bool:
        """Every ticket queued now; waits for one only when idle. False after a Shutdown."""
        idle = not self._live
        while True:
            try:
                ticket = self._inbound.get() if idle else self._inbound.get_nowait()
            except Empty:
                return True
            idle = False
            match ticket:
                case Submit():
                    self._arrive(ticket, out)
                case Abort(rid=rid):
                    if rid in self._live:  # else it ended before the abort arrived
                        self._end(self._live[rid], "client_disconnect", out)
                case SetLimits(max_num_seqs=n):
                    self._scheduler.set_max_num_seqs(n)
                    self._limits = self._limits.model_copy(update={"max_num_seqs": n})
                    self._emit(ev.LimitsChanged(t=self._now(), limits=self._limits))
                case Shutdown():
                    for req in list(self._live.values()):
                        self._end(req, "shutdown", out)
                    return False

    def _arrive(self, ticket: Submit, out: list[tuple[str, Output]]) -> None:
        if ticket.rid in self._live:
            raise ValueError(f"{ticket.rid} is already live; the client names requests uniquely")
        if len(ticket.prompt) + ticket.max_tokens > self._info.max_model_len:
            # The client refuses it. Past that, it would wait at the head for ever (0020).
            raise ValueError(
                f"{ticket.rid} needs more than max_model_len {self._info.max_model_len}"
            )
        stop = StopCheck(
            self._new_detokenizer(), self._info.eos_token_ids, ticket.max_tokens, ticket.stop
        )
        req = Request(ticket, self._next_seq, stop, self._emit, self._now())
        self._next_seq += 1
        self._live[req.rid] = req
        self._scheduler.add(req)
        try:
            req.constrain()
        except ConstraintFailed:
            _log.exception("the constraint of %s failed", req.rid)
            self._end(req, "error", out)

    def _step(self, out: list[tuple[str, Output]]) -> None:
        scheduled = self._scheduler.schedule(self._now())
        if scheduled is None:
            return
        for req, freed in scheduled.preempted:
            self._runner.release(req.seq, freed)  # added again when it is admitted (0038)
        if scheduled.admitted is not None:
            self._runner.add(scheduled.admitted.seq, scheduled.admitted.sampling)
        try:
            result = self._runner.execute(scheduled.plan)
        except Exception:
            # The runner has failed these sequences (decision 0008, invariant 4).
            _log.exception("step failed; failing %s", [r.rid for r in scheduled.rows])
            for req in scheduled.rows:
                self._end(req, "error", out)
            return
        if scheduled.admitted is not None:
            self._scheduler.prefilled(scheduled.admitted)
        t = self._now()
        self._emit(self._step_event(scheduled, result.total_ms, t))
        for req, token in zip(scheduled.rows, result.tokens, strict=True):
            try:
                chunk = req.append(token, t)
            except ConstraintFailed:
                _log.exception("the constraint of %s failed", req.rid)
                self._end(req, "error", out)
                continue
            if chunk.finish_reason is None:
                if chunk.text:
                    out.append((req.rid, Delta(chunk.text)))
                continue
            self._forget(req, held=True)
            out.append(
                (
                    req.rid,
                    Finished(
                        chunk.text,
                        chunk.finish_reason,
                        len(req.prompt),
                        req.generated,
                        req.cached_tokens,
                        req.phases,
                    ),
                )
            )

    def _emit_snapshot(self) -> None:
        """A changed pool, at most every ``SNAPSHOT_EVERY_MS``; at once when the engine goes idle,
        since it then waits for a ticket and the last change would show only after it."""
        t = self._now()
        if self._live and t - self._snapshot_t < SNAPSHOT_EVERY_MS:
            return
        snapshot = self._scheduler.kv_states()
        self._snapshot_t = t  # the build is the cost the interval bounds, emitted or not
        if snapshot == self._snapshot:
            return
        self._snapshot = snapshot
        owners, states = snapshot
        self._emit(ev.KvSnapshot.build(t, list(owners), states))

    def _end(self, req: Request, reason: AbortReason, out: list[tuple[str, Output]]) -> None:
        held = req.state is not RequestState.WAITING
        req.abort(reason, self._now())
        self._forget(req, held)
        out.append((req.rid, Failed(reason)))

    def _forget(self, req: Request, held: bool) -> None:
        """An ended request leaves ``_live`` first, so the bug handler never aborts it."""
        del self._live[req.rid]
        freed = self._scheduler.remove(req)
        if held:
            self._runner.release(req.seq, freed)

    def _step_event(self, scheduled: Scheduled, ms: float, t: float) -> ev.Step:
        match scheduled.plan:
            case PrefillPlan(token_ids=token_ids):
                kind: Literal["prefill", "decode"] = "prefill"
                tokens = len(token_ids)
            case DecodePlan(seqs=seqs):
                kind = "decode"
                tokens = len(seqs)
        self._steps += 1
        return ev.Step(
            t=t,
            n=self._steps,
            kind=kind,
            rids=[r.rid for r in scheduled.rows],
            tokens=tokens,
            ms=ms,
            waiting=self._scheduler.waiting,
            running=self._scheduler.running,
            # Before the rows append: the KV before the step, plus what the step wrote.
            kv_tokens=sum(r.kv_tokens for r in self._live.values()) + tokens,
        )

    def _hello(self) -> ev.Hello:
        kv = self._scheduler.kv_usage()
        return ev.Hello(
            t=self._now(),
            replica=self._config.replica,
            model=self._info.model_id,
            source=self._config.source,
            version=version("ullm"),
            commit=None,
            epoch_unix_ms=self._clock.epoch_unix_ms,
            limits=self._limits,
            kv=ev.KvInfo(
                block_size=kv.block_size,
                num_blocks=kv.num_blocks,
                capacity_tokens=kv.num_blocks * kv.block_size,
            ),
            machine=None,
        )

    def _now(self) -> float:
        return self._clock.now_ms()


def pool_blocks(config: EngineConfig, info: RunnerInfo) -> int:
    """Whole blocks of the byte budget, else as many tokens as the slot budget (0035)."""
    if config.kv_pool_bytes is None:
        return -(-config.max_kv_slots // info.block_size)
    if info.kv_bytes_per_token is None:
        raise ValueError(
            f"kv_pool_bytes is set, but runner {info.model_id} has no kv_bytes_per_token"
        )
    blocks = config.kv_pool_bytes // (info.kv_bytes_per_token * info.block_size)
    if blocks < -(-info.max_model_len // info.block_size):
        # A legal request reserves up to max_model_len tokens and would never be admitted.
        raise ValueError(
            f"kv_pool_bytes {config.kv_pool_bytes} holds {blocks} blocks, "
            f"under one request of max_model_len {info.max_model_len}"
        )
    return blocks
