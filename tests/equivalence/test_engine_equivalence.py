"""Rule 1 through the loop: greedy replies via ``EngineClient`` and ``MLXRunner`` against
mlx-lm, on this machine (decisions 0010 and 0021). The model loads on the test thread and
runs on the engine thread, as the server will run it.

At batch size 1 the tokens must be exactly mlx-lm's. Above 1 the batched forward runs at
another shape and can flip a near-tie, so each token is scored by mlx-lm on uLLM's own
prefix: it must be in mlx-lm's top 2 and within ``BATCH_NEAR_TIE`` of its best.

With the prefix cache on (decision 0037), every prompt runs twice, and the second run hits.
Its reference is mlx-lm started from a prompt cache that holds the same prefix.

With a pool the goldens outgrow (decision 0038), requests are preempted and prefill their
context again; their tokens meet the same near-tie rule."""

import asyncio
import json
import os
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Literal

import pytest
from tests.equivalence.divergence import divergence
from tests.recording import RecordingRunner, tokens_by_rid

from ullm.core.client import EngineClient, RequestStream
from ullm.core.engine import EngineConfig, Finished, Output
from ullm.models import DEFAULT_MODEL
from ullm.runner.base import SamplingParams
from ullm.telemetry import events as ev
from ullm.telemetry.check import check_trace
from ullm.telemetry.trace import frames_from

if TYPE_CHECKING:
    from ullm.runner.mlx_runner import MLXRunner, MLXTokenizer

pytestmark = pytest.mark.mlx

pytest.importorskip("mlx.core")

TOKENS = int(os.environ.get("ULLM_GOLDEN_TOKENS", "32"))  # as test_runner_equivalence.py
GREEDY = SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=None)
BATCH_NEAR_TIE = 0.25  # logprob; the worst measured at batch 8 and 128 tokens (decision 0021)


def _forced_misses(
    model: Any, prompt: list[int], tokens: Sequence[int], cached: int = 0
) -> list[str]:
    """mlx-lm's logprobs at each of ``tokens``, fed ``prompt`` and then ``tokens`` itself as
    ``generate_step`` feeds them, so a prefix that matches mlx-lm is scored with its own
    arithmetic. Names each token outside the top 2 or more than ``BATCH_NEAR_TIE`` behind.
    With ``cached``, the prompt's first ``cached`` tokens come from ``prefix_cache``."""
    import mlx.core as mx
    from mlx_lm.models.cache import make_prompt_cache
    from scripts.make_goldens import prefix_cache

    assert len(prompt) <= 2048, "generate_step prefills a longer prompt in chunks"
    if cached:
        cache = prefix_cache(model, prompt, cached)
        model(mx.array(prompt[cached:-1])[None], cache=cache)
    else:
        cache = make_prompt_cache(model)
        model(mx.array(prompt[:-1])[None], cache=cache)
    misses = []
    for i, (fed, got) in enumerate(zip((prompt[-1], *tokens[:-1]), tokens, strict=True)):
        logits = model(mx.array([[fed]]), cache=cache)[:, -1, :]
        logprobs = (logits - mx.logsumexp(logits, keepdims=True)).squeeze(0).astype(mx.float32)
        gap = float(logprobs.max() - logprobs[got])
        above = int((logprobs > logprobs[got]).sum())
        if above > 1 or gap > BATCH_NEAR_TIE:
            misses.append(f"token {i}: {got} is {gap} behind, {above} tokens above it")
    return misses


def _through_the_engine(
    runner: "MLXRunner",
    tokenizer: "MLXTokenizer",
    cases: list[dict[str, Any]],
    max_num_seqs: int,
    prefix_cache: bool,
) -> list[tuple[list[int], int]]:
    """Each case's greedy tokens and cached tokens, all submitted at once; checks the run's
    own invariants."""
    config = EngineConfig(max_num_seqs=max_num_seqs, prefix_cache=prefix_cache)
    replies, recording, _ = _run(runner, tokenizer, cases, config)
    assert max(len(seqs) for seqs, _ in recording.steps) == max_num_seqs
    assert recording.adds == recording.releases == len(cases)
    return replies


def _run(
    runner: "MLXRunner",
    tokenizer: "MLXTokenizer",
    cases: list[dict[str, Any]],
    config: EngineConfig,
) -> tuple[list[tuple[list[int], int]], RecordingRunner, list[ev.Event]]:
    """Each case's greedy tokens and first cached tokens, all submitted at once; checks that
    every reply finished and the trace."""
    recording = RecordingRunner(runner)
    events: list[ev.Event] = []

    async def main() -> list[tuple[str, list[Output]]]:
        engine = EngineClient.start(recording, tokenizer.detokenizer, config, events.append)
        streams = [
            engine.submit(tuple(case["prompt_ids"]), GREEDY, max_tokens=TOKENS) for case in cases
        ]

        async def drain(stream: RequestStream) -> tuple[str, list[Output]]:
            async with stream:
                return stream.rid, [out async for out in stream]

        replies = await asyncio.gather(*(drain(s) for s in streams))
        await engine.close()
        return replies

    replies = asyncio.run(main())
    assert all(isinstance(outputs[-1], Finished) for _, outputs in replies)
    assert check_trace(frames_from(events, "r1")).problems == []
    sampled = tokens_by_rid(events, recording.steps)
    cached: dict[str, int] = {}
    for e in events:
        if isinstance(e, ev.ReqAdmitted):
            cached.setdefault(e.rid, e.cached_tokens)
    return [(sampled[rid], cached[rid]) for rid, _ in replies], recording, events


@pytest.mark.parametrize("max_num_seqs", [1, 2, 4, 8])
def test_greedy_tokens_through_the_engine_match_mlx_lm_at_each_batch_size(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]", max_num_seqs: int
) -> None:
    """Both KV layouts (rule 1, decision 0034). The block layout must give exactly the
    contiguous layout's tokens, so mlx-lm scores them once for both."""
    from scripts.make_goldens import golden_path, reference

    from ullm.runner.mlx_runner import MLXRunner

    runner, tokenizer = mlx_loaded
    cases: list[dict[str, Any]] = json.loads(golden_path(DEFAULT_MODEL).read_text())["cases"]
    contiguous = MLXRunner(runner.model, runner.info(), kv="contiguous")
    replies = _through_the_engine(runner, tokenizer, cases, max_num_seqs, prefix_cache=False)
    assert replies == _through_the_engine(
        contiguous, tokenizer, cases, max_num_seqs, prefix_cache=False
    ), "the block layout differs from the contiguous layout"
    eos = runner.info().eos_token_ids
    failures = []
    for (got, _), case in zip(replies, cases, strict=True):
        name = case["id"]
        assert len(got) == TOKENS or got[-1] in eos, f"{name} stopped early"
        if max_num_seqs == 1:
            want, margins, _ = reference(
                runner.model, tokenizer.wrapped, case["prompt_ids"], TOKENS
            )
            if got != want:
                failures.append(divergence(name, got, want, margins))
        else:
            failures += [
                f"{name}, {m}" for m in _forced_misses(runner.model, case["prompt_ids"], got)
            ]
    assert not failures, "the engine differs from mlx-lm:\n" + "\n".join(failures)


@pytest.mark.parametrize("max_num_seqs", [1, 2, 4, 8])
def test_a_prompt_run_twice_with_the_cache_on_matches_mlx_lm_from_the_same_prefix(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]", max_num_seqs: int
) -> None:
    from scripts.make_goldens import golden_path, reference

    runner, tokenizer = mlx_loaded
    cases: list[dict[str, Any]] = json.loads(golden_path(DEFAULT_MODEL).read_text())["cases"]
    twice = cases + cases
    replies = _through_the_engine(runner, tokenizer, twice, max_num_seqs, prefix_cache=True)
    eos = runner.info().eos_token_ids
    failures = []
    for i, ((got, cached), case) in enumerate(zip(replies, twice, strict=True)):
        hit = 16 * ((len(case["prompt_ids"]) - 1) // 16) if i >= len(cases) else 0
        name = f"{case['id']} (cached {cached})"
        assert cached == hit, name
        assert len(got) == TOKENS or got[-1] in eos, f"{name} stopped early"
        if max_num_seqs == 1:
            want, margins, _ = reference(
                runner.model, tokenizer.wrapped, case["prompt_ids"], TOKENS, cached=cached
            )
            if got != want:
                failures.append(divergence(name, got, want, margins))
        else:
            misses = _forced_misses(runner.model, case["prompt_ids"], got, cached)
            failures += [f"{name}, {m}" for m in misses]
    assert not failures, "the engine with a prefix hit differs from mlx-lm:\n" + "\n".join(failures)


@pytest.mark.parametrize("max_num_seqs", [2, 4, 8])
def test_greedy_tokens_through_a_pool_that_forces_preemptions_meet_the_near_tie_rule(
    mlx_loaded: "tuple[MLXRunner, MLXTokenizer]", max_num_seqs: int
) -> None:
    """Rule 1 with a forced preemption through the loop (decision 0038). Preemption needs two
    rows, so decision 0021's rule applies, scored on uLLM's own prefix. The runner reports a
    short ``max_model_len``, so the engine accepts a pool that the short goldens outgrow."""
    import dataclasses

    from scripts.make_goldens import golden_path

    from ullm.runner.mlx_runner import MLXRunner

    runner, tokenizer = mlx_loaded
    cases: list[dict[str, Any]] = json.loads(golden_path(DEFAULT_MODEL).read_text())["cases"]
    short = [c for c in cases if len(c["prompt_ids"]) < 64]
    assert len(short) >= max_num_seqs
    block = runner.info().block_size
    tokens = -(-(max(len(c["prompt_ids"]) for c in short) + TOKENS) // block) * block
    info = dataclasses.replace(runner.info(), max_model_len=tokens)
    assert info.kv_bytes_per_token is not None
    config = EngineConfig(max_num_seqs=max_num_seqs, kv_pool_bytes=tokens * info.kv_bytes_per_token)
    layouts = {}
    runs: list[tuple[Literal["blocks", "contiguous"], bool]] = [
        ("blocks", True),
        ("blocks", False),
        ("contiguous", False),
    ]
    for kv, cache in runs:
        small = MLXRunner(runner.model, info, kv=kv)
        layouts[kv, cache] = _run(small, tokenizer, short, replace(config, prefix_cache=cache))
    assert layouts["blocks", False][0] == layouts["contiguous", False][0], (
        "the block layout differs from the contiguous layout"
    )
    eos = runner.info().eos_token_ids
    failures = []
    for (kv, cache), (replies, recording, events) in layouts.items():
        preempted = sum(isinstance(e, ev.ReqPreempted) for e in events)
        assert preempted > 0, f"{kv}, cache {cache}: the pool never ran short"
        assert recording.adds == recording.releases == len(short) + preempted
        for (got, _), case in zip(replies, short, strict=True):
            name = f"{case['id']} ({kv}, cache {cache})"
            assert len(got) == TOKENS or got[-1] in eos, f"{name} stopped early"
            misses = _forced_misses(runner.model, case["prompt_ids"], got)
            failures += [f"{name}, {m}" for m in misses]
    assert not failures, "the engine with preemptions differs from mlx-lm:\n" + "\n".join(failures)
