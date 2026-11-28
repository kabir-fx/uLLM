"""Rule 1 for one request: ``MLXRunner``'s greedy tokens equal mlx-lm's (E1, decision 0008).

The reference is mlx-lm's own generation loop, run here on the same machine,
in the same session and on the same weights, not the committed goldens: bf16
near-ties flip across machines (decision 0006), but not between two runs on
one GPU. So the match must be exact. Decision 0008 measured that a single
``[1, L]`` prefill differs from mlx-lm at margins of 0.0 and 0.125, which a
near-tie allowance would hide.

With a prefix hit (decision 0036), the reference is mlx-lm started from a prompt cache that
holds the same prefix, so the match stays exact.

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
        got = tokenizer.render(prompts[case["id"]], TEMPLATE_KWARGS)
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
    cached = blocks.allocate_prompt(seq, prompt, share=True)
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
