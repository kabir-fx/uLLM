"""Which requests run next (E6, decisions 0010 and 0038). Pure decisions; it never calls the
runner.

E6's first step, removing finished requests, happens at the end of the step
that finished them, so a reply's last chunk is not delayed a step.
"""

from collections import deque
from dataclasses import dataclass

from ullm.core.block_manager import BlockManager, KvUsage
from ullm.core.request import Request
from ullm.runner.base import BlockId, DecodePlan, StepPlan


@dataclass(frozen=True, slots=True)
class Scheduled:
    plan: StepPlan
    rows: tuple[Request, ...]  # one per sampled row, in plan order
    admitted: Request | None  # admitted this step: the engine adds it, then calls prefilled
    preempted: tuple[tuple[Request, tuple[BlockId, ...]], ...] = ()  # each with its Free blocks


class Scheduler:
    def __init__(
        self,
        max_num_seqs: int,
        max_kv_slots: int,
        block_size: int,
        num_blocks: int,
        prefix_cache: bool,
    ) -> None:
        self._max_num_seqs = max_num_seqs
        self._prefix_cache = prefix_cache
        self._max_kv_slots = max_kv_slots
        self._blocks = BlockManager(num_blocks, block_size)
        self._waiting: deque[Request] = deque()
        self._running: list[Request] = []  # admitted: prefilling or running

    @property
    def waiting(self) -> int:
        return len(self._waiting)

    @property
    def running(self) -> int:
        return len(self._running)

    def kv_usage(self) -> KvUsage:
        return self._blocks.usage()

    def kv_states(self) -> tuple[tuple[str, ...], bytes]:
        """``BlockManager.states`` with each owner named by its request id."""
        owners, states = self._blocks.states()
        rid = {r.seq: r.rid for r in self._running}
        return tuple(rid[seq] for seq in owners), states

    def set_max_num_seqs(self, n: int) -> None:
        """Binds at the next admission: running rows stay (decision 0053)."""
        self._max_num_seqs = n

    def add(self, req: Request) -> None:
        self._waiting.append(req)

    def remove(self, req: Request) -> tuple[BlockId, ...]:
        """The blocks that became Free: none for a request that was still waiting."""
        if req in self._running:
            self._running.remove(req)
            return self._blocks.free(req.seq)
        if req in self._waiting:
            self._waiting.remove(req)
            return ()
        raise ValueError(f"{req.rid} is not scheduled")

    def schedule(self, t: float) -> Scheduled | None:
        """One prefill for the oldest waiting request if it fits, else one decode (DEC-7).

        A head that does not fit admits nobody, so no request skips ahead of it.
        """
        if self._waiting and self._fits(self._waiting[0]):
            req = self._waiting.popleft()
            cached = self._blocks.allocate_prompt(
                req.seq, req.context, share=self._prefix_cache, salt=req.cache_salt
            )
            req.admit(t, cached)
            self._running.append(req)
            prefill = req.prefill_plan(self._blocks.table(req.seq))
            return Scheduled(plan=prefill, rows=(req,), admitted=req)
        if self._running:
            preempted = []
            while len(self._running) > 1 and not self._blocks.can_append_all(
                [r.seq for r in self._running]
            ):
                preempted.append(self._preempt(t))
            rows = tuple(self._running)
            for r in rows:
                self._blocks.append_slot(r.seq)
            masks = tuple(r.mask for r in rows)
            plan = DecodePlan(
                seqs=tuple(r.seq for r in rows),
                token_ids=tuple(r.decode_input() for r in rows),
                blocks=tuple(self._blocks.table(r.seq) for r in rows),
                masks=masks if any(m is not None for m in masks) else (),
            )
            return Scheduled(plan=plan, rows=rows, admitted=None, preempted=tuple(preempted))
        return None

    def prefilled(self, req: Request) -> None:
        """The admitted request's prefill returned: its full prompt blocks join the cache."""
        self._blocks.cache_prompt(req.seq)

    def _preempt(self, t: float) -> tuple[Request, tuple[BlockId, ...]]:
        """The newest row has the least work to redo (E11). Its full blocks stay Cached when
        the cache is on, so its next prefill hits them."""
        victim = self._running.pop()
        if self._prefix_cache:
            self._blocks.cache_held(victim.seq, victim.context[: victim.kv_tokens])
        held = len(self._blocks.table(victim.seq))
        freed = self._blocks.free(victim.seq)
        victim.preempt(t, blocks_freed=held)
        self._waiting.appendleft(victim)
        return victim, freed

    def _fits(self, req: Request) -> bool:
        """The working tensor pads every row to the longest reservation, so each row reserves
        its most there (decision 0020). The pool needs only the context after prefix hits,
        and one spare block per row so the next decode preempts nobody (decision 0038). A row
        alone needs no spare: the pool holds a whole ``max_model_len`` request (0035)."""
        batch = (*self._running, req)
        longest = max(r.kv_reservation for r in batch)
        spare = len(batch) if self._running else 0
        return (
            len(batch) <= self._max_num_seqs
            and len(batch) * longest <= self._max_kv_slots
            and self._blocks.prompt_fits(
                req.context, self._prefix_cache, spare, salt=req.cache_salt
            )
        )
