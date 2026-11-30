"""Rule 1 for one request: ``MLXRunner``'s greedy tokens equal mlx-lm's (E1, decision 0008).

The reference is mlx-lm's own generation loop, run here on the same machine,
in the same session and on the same weights, not the committed goldens: bf16
near-ties flip across machines (decision 0006), but not between two runs on
one GPU. So the match must be exact. Decision 0008 measured that a single
``[1, L]`` prefill differs from mlx-lm at margins of 0.0 and 0.125, which a
near-tie allowance would hide.

With a prefix hit (decision 0037), the reference is mlx-lm started from a prompt cache that
holds the same prefix, so the match stays exact. After a forced preemption (decision 0038),
it is mlx-lm restarted from the context the sequence held.

Also E1's chat-template golden: ``MLXTokenizer.render`` gives each golden's
prompt token IDs.
"""

import json
import os
from typing import TYPE_CHECKING, Any

import pytest
from tests.equivalence.divergence import divergence
from tests.plans import Plans

from ullm.core.block_manager import BlockManager
from ullm.models import DEFAULT_MODEL
from ullm.runner.base import DecodePlan, PrefillPlan, SamplingParams, Tokenizer

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer

pytestmark = pytest.mark.mlx

pytest.importorskip("mlx.core")

TOKENS = int(os.environ.get("ULLM_GOLDEN_TOKENS", "32"))  # as test_goldens.py; 128 is the full run
GREEDY = SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=None)


@pytest.fixture(scope="module")
def golden() -> dict[str, Any]:
    from scripts.make_goldens import golden_path

    data: dict[str, Any] = json.loads(golden_path(DEFAULT_MODEL).read_text())
    return data


def _generate(runner: "MLXRunner", seq: int, prompt: tuple[int, ...], max_tokens: int) -> list[int]:
    plans = Plans()
    eos = runner.info().eos_token_ids
    runner.add(seq, GREEDY)
    tokens = list(runner.execute(plans.prefill(seq=seq, token_ids=prompt, start=0)).tokens)
    while tokens[-1] not in eos and len(tokens) < max_tokens:
        tokens += runner.execute(plans.decode(seqs=(seq,), token_ids=(tokens[-1],))).tokens
    runner.release(seq, plans.release(seq))
    return tokens


def test_render_gives_the_golden_prompt_ids(
    golden: dict[str, Any], mlx_loaded: "tuple[MLXRunner, MLXTokenizer]"
) -> None:
    from scripts.make_goldens import PROMPTS, TEMPLATE_KWARGS

    _, mlx_tokenizer = mlx_loaded
    tokenizer: Tokenizer = mlx_tokenizer  # MLXTokenizer must satisfy the MLX-free protocol
    prompts = {c["id"]: c["messages"] for c in json.loads(PROMPTS.read_text())["cases"]}
    for case in golden["cases"]:
        got = tokenizer.render(prompts[case["id"]], TEMPLATE_KWARGS, tools=())
        assert got == tuple(case["prompt_ids"]), f"{case['id']}: chat template renders differently"


def test_greedy_tokens_equal_mlx_lm_on_this_machine(
    golden: dict[str, Any], mlx_loaded: "tuple[MLXRunner, MLXTokenizer]"
) -> None:
    from scripts.make_goldens import reference

    runner, tokenizer = mlx_loaded
    failures = []
    for seq, case in enumerate(golden["cases"]):
        want, margins, _ = reference(runner.model, tokenizer.wrapped, case["prompt_ids"], TOKENS)
        got = _generate(runner, seq, tuple(case["prompt_ids"]), TOKENS)
        if got != want:
            failures.append(divergence(case["id"], got, want, margins))
    assert not failures, "MLXRunner differs from mlx-lm:\n" + "\n".join(failures)


def _served(
    runner: "MLXRunner", blocks: BlockManager, seq: int, prompt: tuple[int, ...], max_tokens: int
) -> tuple[list[int], int]:
    """Greedy tokens and the cached tokens, with tables from the core's block manager."""
    eos = runner.info().eos_token_ids
    cached = blocks.allocate_prompt(seq, prompt, share=True, salt=None)
    runner.add(seq, GREEDY)
    plan = PrefillPlan(seq, prompt[cached:], cached, blocks.table(seq))
    tokens = list(runner.execute(plan).tokens)
    blocks.cache_prompt(seq)
    while tokens[-1] not in eos and len(tokens) < max_tokens:
        blocks.append_slot(seq)
        decode = DecodePlan((seq,), (tokens[-1],), (blocks.table(seq),))
        tokens += runner.execute(decode).tokens
    runner.release(seq, blocks.free(seq))
    return tokens, cached


def test_a_prefix_hit_gives_mlx_lms_tokens_from_the_same_prompt_cache(
    golden: dict[str, Any], mlx_loaded: "tuple[MLXRunner, MLXTokenizer]"
) -> None:
    from scripts.make_goldens import reference

    runner, tokenizer = mlx_loaded
    blocks = BlockManager(num_blocks=1024, block_size=runner.info().block_size)
    failures = []
    for i, case in enumerate(golden["cases"]):
        prompt = tuple(case["prompt_ids"])
        _, cold = _served(runner, blocks, 1000 + 2 * i, prompt, TOKENS)
        got, cached = _served(runner, blocks, 1001 + 2 * i, prompt, TOKENS)
        assert (cold, cached) == (0, 16 * ((len(prompt) - 1) // 16)), case["id"]
        want, margins, _ = reference(
            runner.model, tokenizer.wrapped, case["prompt_ids"], TOKENS, cached=cached
        )
        if got != want:
            failures.append(divergence(case["id"], got, want, margins))
    assert not failures, "a prefix hit differs from mlx-lm's prompt cache:\n" + "\n".join(failures)


def _restarted(
    model: Any, tokenizer: Any, prompt: list[int], sampled: list[int], cached: int, max_tokens: int
) -> tuple[list[int], list[float]]:
    """mlx-lm's greedy tokens and top-2 margins, restarted from ``prompt + sampled`` (decision
    0038). Its first ``cached`` tokens come from mlx-lm's own cache as its decode wrote them,
    trimmed to them: the blocks a preempted sequence finds Cached."""
    import mlx.core as mx
    from mlx_lm.generate import generate_step
    from mlx_lm.models.cache import make_prompt_cache, trim_prompt_cache

    context = [*prompt, *sampled]
    cache = make_prompt_cache(model)
    if cached:
        model(mx.array(prompt[:-1])[None], cache=cache)
        for fed in context[len(prompt) - 1 : -1]:
            model(mx.array([[fed]]), cache=cache)
        trim_prompt_cache(cache, len(context) - 1 - cached)
    eos = set(tokenizer.eos_token_ids)
    tokens: list[int] = []
    margins: list[float] = []
    steps = generate_step(
        mx.array(context[cached:]), model, max_tokens=max_tokens, prompt_cache=cache
    )
    for token, logprobs in steps:
        top2 = mx.topk(logprobs.astype(mx.float32), 2)
        margins.append(round(float(top2.max() - top2.min()), 4))
        tokens.append(int(token))
        if tokens[-1] in eos:
            break
    return tokens, margins


def _preempted(
    runner: "MLXRunner",
    blocks: BlockManager,
    seq: int,
    prompt: tuple[int, ...],
    after: int,
    share: bool,
) -> tuple[list[int], int]:
    """Greedy tokens of a sequence the core preempts after ``after`` sampled tokens, as
    ``Scheduler`` does: keys for its full blocks when ``share``, release, add, prefill its
    context after the hits. Returns the tokens and the hits of the second prefill."""
    eos = runner.info().eos_token_ids

    def admitted(context: tuple[int, ...]) -> list[int]:
        cached = blocks.allocate_prompt(seq, context, share=share, salt=None)
        runner.add(seq, GREEDY)
        plan = PrefillPlan(seq, context[cached:], cached, blocks.table(seq))
        out = list(runner.execute(plan).tokens)
        blocks.cache_prompt(seq)
        hits.append(cached)
        return out

    hits: list[int] = []
    tokens = admitted(prompt)
    while tokens[-1] not in eos and len(tokens) < TOKENS:
        if len(tokens) == after:
            if share:
                blocks.cache_held(seq, (*prompt, *tokens[:-1]))
            runner.release(seq, blocks.free(seq))
            tokens += admitted((*prompt, *tokens))
            continue
        blocks.append_slot(seq)
        decode = DecodePlan((seq,), (tokens[-1],), (blocks.table(seq),))
        tokens += runner.execute(decode).tokens
    runner.release(seq, blocks.free(seq))
    return tokens, hits[-1]


@pytest.mark.parametrize("share", [False, True], ids=["cache off", "cache on"])
def test_a_preempted_sequence_continues_with_mlx_lms_tokens_restarted_from_its_context(
    golden: dict[str, Any], mlx_loaded: "tuple[MLXRunner, MLXTokenizer]", share: bool
) -> None:
    """Rule 1 with a forced preemption (decision 0038). Plain mlx-lm is not the reference:
    the re-prefill is a forward of another shape, which flips near-ties (0008, measured in
    0038)."""
    runner, tokenizer = mlx_loaded
    failures = []
    compared: set[int] = set()
    for i, case in enumerate(golden["cases"]):
        for after in (1, 8, 17):
            # A pool of its own, so no run hits blocks that another run's prefill wrote.
            blocks = BlockManager(num_blocks=64, block_size=runner.info().block_size)
            prompt = tuple(case["prompt_ids"])
            got, cached = _preempted(runner, blocks, 2000 + i, prompt, after, share)
            if len(got) <= after:
                continue  # it ended before the preemption
            compared.add(after)
            full = 16 * ((len(prompt) + after - 1) // 16)
            assert cached == (full if share else 0), case["id"]
            want, margins = _restarted(
                runner.model,
                tokenizer.wrapped,
                case["prompt_ids"],
                got[:after],
                cached,
                TOKENS - after,
            )
            if got[after:] != want:
                name = f"{case['id']} preempted after {after}"
                failures.append(divergence(name, got[after:], want, margins))
    assert compared == {1, 8, 17}, "a preemption point was never reached"
    assert not failures, "a preempted sequence differs from mlx-lm restarted:\n" + "\n".join(
        failures
    )
