"""A runner that writes a fixed reply, so a test can make the model write a tool call."""

from collections.abc import Mapping, Sequence

from ullm.runner.base import (
    BlockId,
    DecodePlan,
    PrefillPlan,
    RunnerInfo,
    SamplingParams,
    SeqId,
    StepPlan,
    StepResult,
    TemplateMessage,
)
from ullm.runner.detokenizer import ByteDetokenizer
from ullm.runner.fake_runner import FakeTokenizer
from ullm.runner.ledger import SeqLedger

EOS = 0
INFO = RunnerInfo(
    model_id="scripted", vocab_size=257, eos_token_ids=frozenset({EOS}), max_model_len=4096
)


def tokens(text: str) -> tuple[int, ...]:
    """The text in ``ScriptedTokenizer``'s vocabulary: UTF-8 byte ``b`` is token ``b + 1``."""
    return tuple(b + 1 for b in text.encode())


class ScriptedRunner:
    """A sequence added with seed ``s`` samples ``tokens(replies[s])``, then EOS forever."""

    def __init__(self, replies: Mapping[int, str], info: RunnerInfo = INFO) -> None:
        self._replies = {seed: tokens(text) for seed, text in replies.items()}
        self._info = info
        self._ledger = SeqLedger(info)
        self._reply: dict[SeqId, tuple[int, ...]] = {}
        self._sampled: dict[SeqId, int] = {}

    def info(self) -> RunnerInfo:
        return self._info

    def add(self, seq: SeqId, sampling: SamplingParams) -> None:
        self._ledger.add(seq)
        self._reply[seq] = self._replies[sampling.seed or 0]
        self._sampled[seq] = 0

    def release(self, seq: SeqId, freed: tuple[BlockId, ...]) -> None:
        self._ledger.release(seq, freed)
        del self._reply[seq], self._sampled[seq]

    def execute(self, plan: StepPlan) -> StepResult:
        with self._ledger.step(plan):
            match plan:
                case PrefillPlan(seq=seq, sample=sample):
                    rows = [seq] if sample else []
                case DecodePlan(seqs=seqs):
                    rows = list(seqs)
            out = tuple(self._next(seq) for seq in rows)
        return StepResult(tokens=out, forward_ms=0.1, total_ms=0.1)

    def _next(self, seq: SeqId) -> int:
        reply, n = self._reply[seq], self._sampled[seq]
        self._sampled[seq] = n + 1
        return reply[n] if n < len(reply) else EOS


class ScriptedTokenizer:
    """``FakeTokenizer``'s prompts, with replies spelled back as the bytes the tokens name.
    Records every prompt it renders."""

    def __init__(self) -> None:
        self._fake = FakeTokenizer()
        self.prompts: list[tuple[int, ...]] = []

    def render(
        self,
        messages: Sequence[TemplateMessage],
        template_kwargs: Mapping[str, object],
        *,
        tools: Sequence[Mapping[str, object]],
    ) -> tuple[int, ...]:
        prompt = self._fake.render(messages, template_kwargs, tools=tools)
        self.prompts.append(prompt)
        return prompt

    def detokenizer(self) -> ByteDetokenizer:
        return ByteDetokenizer(self.token_bytes())

    def token_bytes(self) -> tuple[bytes, ...]:
        return self._fake.token_bytes()
