"""One request and its state machine (E4, decision 0010). Engine thread only.

Every state change goes through ``_move``, which checks ``TRANSITIONS``, and
each public method emits its event, so no transition happens without one.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Final, Literal

from ullm.core.stop import Chunk, StopCheck
from ullm.runner.base import BlockId, Mask, PrefillPlan, SamplingParams, SeqId
from ullm.telemetry import events as ev

if TYPE_CHECKING:
    from ullm.core.engine import Submit


class RequestState(Enum):
    WAITING = "waiting"
    PREFILLING = "prefilling"
    RUNNING = "running"
    PREEMPTED = "preempted"
    FINISHED = "finished"
    ABORTED = "aborted"


_S = RequestState
TRANSITIONS: Final[Mapping[RequestState, frozenset[RequestState]]] = {
    _S.WAITING: frozenset({_S.PREFILLING, _S.ABORTED}),
    _S.PREFILLING: frozenset({_S.RUNNING, _S.ABORTED}),
    _S.RUNNING: frozenset({_S.FINISHED, _S.PREEMPTED, _S.ABORTED}),
    _S.PREEMPTED: frozenset({_S.WAITING, _S.ABORTED}),
    _S.FINISHED: frozenset(),
    _S.ABORTED: frozenset(),
}

AbortReason = Literal["client_disconnect", "shutdown", "error"]  # the C2 req.aborted reasons
Emit = Callable[[ev.Event], None]  # appends; never blocks (rule 5)


class IllegalTransition(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Phases:
    """A finished request's phase times on the telemetry clock; the API thread turns them
    into spans (decision 0052)."""

    arrived_ms: float
    admitted_ms: float  # the first admission
    first_token_ms: float
    finished_ms: float
    preemptions: int


class Request:
    def __init__(self, ticket: "Submit", seq: SeqId, stop: StopCheck, emit: Emit, t: float) -> None:
        self._ticket = ticket
        self._seq = seq
        self._stop = stop
        self._emit = emit
        self._state = _S.WAITING
        self._output: list[int] = []
        self._prefilled = 0  # context tokens in the runner's KV: PREFILLING's progress (E13)
        self._cached = 0  # prompt tokens from the first admission's prefix hits (0037, 0038)
        self._arrived = t
        self._admitted = t
        self._first = t
        self._queued = t  # when it last joined the waiting queue
        self._finished_t = t
        self._preemptions = 0
        self._mask: Mask | None = None  # the constraint's allowed tokens for the next sample
        emit(
            ev.ReqArrived(
                t=t,
                rid=ticket.rid,
                prompt_tokens=len(ticket.prompt),
                max_tokens=ticket.max_tokens,
                tenant=ticket.tenant,
            )
        )

    @property
    def rid(self) -> str:
        return self._ticket.rid

    @property
    def seq(self) -> SeqId:
        return self._seq

    @property
    def prompt(self) -> tuple[int, ...]:
        return self._ticket.prompt

    @property
    def sampling(self) -> SamplingParams:
        return self._ticket.sampling

    @property
    def trace(self) -> str | None:
        return self._ticket.trace

    @property
    def tenant(self) -> str | None:
        return self._ticket.tenant

    @property
    def cache_salt(self) -> str | None:
        return self._ticket.cache_salt

    @property
    def mask(self) -> Mask | None:
        return self._mask

    @property
    def state(self) -> RequestState:
        return self._state

    @property
    def generated(self) -> int:
        """Tokens sampled for this request, the end token included."""
        return len(self._output)

    @property
    def cached_tokens(self) -> int:
        return self._cached

    @property
    def phases(self) -> Phases:
        if self._state is not _S.FINISHED:
            raise IllegalTransition(f"{self.rid}: phases of a request that is {self._state}")
        return Phases(
            self._arrived, self._admitted, self._first, self._finished_t, self._preemptions
        )

    @property
    def context(self) -> tuple[int, ...]:
        """What an admission prefills: the prompt, then every token sampled before a
        preemption (decision 0038)."""
        return (*self.prompt, *self._output)

    @property
    def kv_tokens(self) -> int:
        """Tokens in the runner's KV: the last sampled token is fed by the next decode."""
        if self._state in {_S.RUNNING, _S.FINISHED}:
            return len(self.prompt) + len(self._output) - 1
        return self._prefilled if self._state is _S.PREFILLING else 0

    @property
    def kv_reservation(self) -> int:
        """An upper bound on the slots this request's KV row can hold (decision 0020)."""
        return len(self.prompt) + self._ticket.max_tokens

    def constrain(self) -> None:
        """The first mask, at arrival. Raises ``ConstraintFailed``."""
        if self._ticket.constraint is not None:
            self._mask = self._ticket.constraint.allowed()

    def admit(self, t: float, cached: int) -> None:
        """``cached`` context tokens are already in shared blocks: the prefill starts after
        them. The reply's usage keeps the first admission's hits, which describe its prompt."""
        self._move(_S.PREFILLING)
        if not self._output:
            self._admitted = t
            self._cached = cached
        self._prefilled = cached
        self._emit(
            ev.ReqAdmitted(t=t, rid=self.rid, queue_ms=t - self._queued, cached_tokens=cached)
        )

    def append(self, token: int, t: float) -> Chunk:
        if self._state not in {_S.PREFILLING, _S.RUNNING}:
            raise IllegalTransition(f"{self.rid}: a token for a request that is {self._state}")
        chunk = self._stop.add(token)
        self._output.append(token)
        if self._state is _S.PREFILLING:
            self._move(_S.RUNNING)
            if len(self._output) == 1:
                self._first = t
                self._emit(ev.ReqFirstToken(t=t, rid=self.rid, ttft_ms=t - self._arrived))
        if chunk.finish_reason is not None:
            self._move(_S.FINISHED)
            self._finished_t = t
            self._emit(self._finished(chunk.finish_reason, t))
        elif self._ticket.constraint is not None:
            # The constraint accepts exactly _output, so a preempted request's mask stays right.
            self._ticket.constraint.accept(token)
            self._mask = self._ticket.constraint.allowed()
        return chunk

    def preempt(self, t: float, blocks_freed: int) -> None:
        """Back to the waiting queue holding no KV. Its sampled tokens stay, so the next
        admission prefills them and the reply goes on without repeating (E11)."""
        self._move(_S.PREEMPTED)
        self._emit(
            ev.ReqPreempted(
                t=t, rid=self.rid, completion_tokens=len(self._output), blocks_freed=blocks_freed
            )
        )
        self._move(_S.WAITING)
        self._queued = t
        self._preemptions += 1

    def abort(self, reason: AbortReason, t: float) -> None:
        self._move(_S.ABORTED)
        self._emit(
            ev.ReqAborted(t=t, rid=self.rid, reason=reason, completion_tokens=len(self._output))
        )

    def prefill_plan(self, blocks: tuple[BlockId, ...]) -> PrefillPlan:
        return PrefillPlan(
            seq=self._seq,
            token_ids=self.context[self._prefilled :],
            start=self._prefilled,
            blocks=blocks,
            mask=self._mask,
        )

    def decode_input(self) -> int:
        return self._output[-1]

    def _finished(self, reason: Literal["stop", "length"], t: float) -> ev.ReqFinished:
        n = len(self._output)
        return ev.ReqFinished(
            t=t,
            rid=self.rid,
            reason=reason,
            usage=ev.TokenUsage(
                prompt_tokens=len(self.prompt), completion_tokens=n, cached_tokens=self._cached
            ),
            timings=ev.Timings(
                queue_ms=self._admitted - self._arrived,
                ttft_ms=self._first - self._arrived,
                tpot_ms=(t - self._first) / (n - 1) if n > 1 else None,
                e2e_ms=t - self._arrived,
            ),
        )

    def _move(self, to: RequestState) -> None:
        if to not in TRANSITIONS[self._state]:
            raise IllegalTransition(f"{self.rid}: {self._state} cannot move to {to}")
        self._state = to
