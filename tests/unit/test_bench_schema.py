"""The group file refuses what a session would only find out halfway (decision 0016)."""

import json
from pathlib import Path

import pytest
from bench.plan import in_order, plan
from bench.schema import Group, TraceWorkload, Workload, load_any, load_workload
from pydantic import ValidationError

from ullm.models import DEFAULT_MODEL


def _group(servers: str, launch: str, extra_body: dict[str, object]) -> dict[str, object]:
    spec = {"launch": "x", "model": None, "footprint_gb": 1.0}
    return {
        "name": "g",
        "concurrency": 1,
        "servers": servers,
        "prompts_per_chunk": 2,
        "warmup_per_chunk": 1,
        "seed": 0,
        "baseline": {"name": "base", **spec},
        "engines": [{"name": "other", **spec, "launch": launch, "extra_body": extra_body}],
        "gates": {"twin_tpot_peak": 0.1, "twin_tpot_sustained": 0.1},
    }


def test_a_group_whose_engine_replaces_a_common_request_field_is_refused() -> None:
    with pytest.raises(ValidationError, match="temperature"):
        Group.model_validate(_group("resident", "x", {"temperature": 1}))


def test_a_resident_server_cannot_name_a_block() -> None:
    # A resident server starts once, before any block (decision 0028).
    launch = "x --record {out}/r-{block}.jsonl.gz"
    with pytest.raises(ValidationError, match="block"):
        Group.model_validate(_group("resident", launch, {}))
    Group.model_validate(_group("per_chunk", launch, {}))


@pytest.mark.parametrize("name", ["m1-c1", "m1-c8"])
def test_the_m1_groups_rerun_ullm_at_batch_size_1_as_committed(name: str) -> None:
    # M1-T7 measured uLLM sequential; the engine batches by default since M2-T2 (0020).
    path = Path(__file__).parents[2] / "bench" / "groups" / f"{name}.json"
    group = Group.model_validate_json(path.read_text())
    [ullm] = [e for e in group.engines if e.name == "ullm"]
    assert ullm.launch.split()[-2:] == ["--max-num-seqs", "1"]


@pytest.mark.parametrize(
    "path", sorted((Path(__file__).parents[2] / "bench/groups").glob("*.json")), ids=str
)
def test_every_committed_group_is_valid(path: Path) -> None:
    Group.model_validate_json(path.read_text())


SWEEP = {1: 21, 2: 21, 4: 21, 8: 10, 16: 8}


@pytest.mark.parametrize(("concurrency", "blocks"), SWEEP.items())
def test_each_sweep_group_runs_the_same_engines_and_plans_its_blocks(
    concurrency: int, blocks: int
) -> None:
    # Decision 0028: one baseline and one uLLM configuration at every concurrency.
    root = Path(__file__).parents[2]
    group = Group.model_validate_json((root / f"bench/groups/m2-c{concurrency}.json").read_text())
    assert group.concurrency == concurrency
    assert group.servers == "per_chunk"
    assert group.baseline.name == "mlx-lm-batched-no-cache"
    names = [e.name for e in group.engines]
    # At c16 batched mlx-lm with its prompt cache ran out of GPU memory: m2-c16-cache shows it.
    expected = {1: ["ullm", "mlx-lm-batched", "mlx-lm-sequential-no-cache"], 16: ["ullm"]}
    assert names == expected.get(concurrency, ["ullm", "mlx-lm-batched"])
    [ullm] = [e for e in group.engines if e.name == "ullm"]
    assert "--max-num-seqs 16" in ullm.launch
    assert "{block}" in ullm.launch
    workload = load_workload(root / "bench/workloads/a.json")
    p = plan(workload.requests, names, group.prompts_per_chunk, group.warmup_per_chunk, 0)
    assert len(p.blocks) == blocks


def test_the_c16_cache_group_runs_cached_mlx_lm_against_the_c16_baseline() -> None:
    root = Path(__file__).parents[2] / "bench/groups"
    sweep = Group.model_validate_json((root / "m2-c16.json").read_text())
    cache = Group.model_validate_json((root / "m2-c16-cache.json").read_text())
    assert cache.baseline == sweep.baseline
    assert [e.name for e in cache.engines] == ["mlx-lm-batched"]
    assert "--prompt-cache-size" not in cache.engines[0].launch


ULLM_RECORD = "--record {out}/{name}-{block}.jsonl.gz"
MLX_NO_CACHE = "--prompt-cache-size 0"


def _m3(name: str) -> Group:
    return Group.model_validate_json(
        (Path(__file__).parents[2] / f"bench/groups/{name}.json").read_text()
    )


@pytest.mark.parametrize(("concurrency", "blocks"), [(4, 21), (8, 10)])
def test_each_workload_b_group_pairs_ullm_with_the_cache_on_against_it_off(
    concurrency: int, blocks: int
) -> None:
    # Decision 0042: uLLM with the cache off is the baseline, as mlx-lm cannot be on 16 GB.
    group = _m3(f"m3-b-c{concurrency}")
    assert group.concurrency == concurrency
    assert group.servers == "per_chunk"
    assert group.in_order is None
    assert group.baseline.name == "ullm-cache-off"
    assert "--prefix-cache off" in group.baseline.launch
    [on, mlx] = group.engines
    assert on.name == "ullm-cache-on"
    assert "--prefix-cache on" in on.launch
    assert mlx.name == "mlx-lm-batched-no-cache"
    assert MLX_NO_CACHE in mlx.launch
    for ullm in (group.baseline, on):
        assert "--max-num-seqs 16" in ullm.launch
        assert ULLM_RECORD in ullm.launch
    workload = load_workload(Path(__file__).parents[2] / "bench/workloads/b-session.json")
    names = [s.name for s in group.servers_in_order]
    p = plan(workload.requests, names, group.prompts_per_chunk, group.warmup_per_chunk, 0)
    assert len(p.blocks) == blocks
    assert group.prompts_per_chunk >= 3 * concurrency


def test_the_cached_mlx_lm_attempt_on_b_runs_against_the_c8_baseline() -> None:
    attempt, b = _m3("m3-b-c8-mlx-cache"), _m3("m3-b-c8")
    assert attempt.baseline == b.baseline
    assert attempt.prompts_per_chunk == b.prompts_per_chunk
    [mlx] = attempt.engines
    assert mlx.name == "mlx-lm-batched"
    assert "--prompt-cache-size" not in mlx.launch


@pytest.mark.parametrize("name", ["m3-c-c8", "m3-c-c8-mlx"])
def test_each_workload_c_group_sends_c_in_order_warmed_up_from_workload_a(name: str) -> None:
    root = Path(__file__).parents[2]
    group = _m3(name)
    assert group.concurrency == 8
    assert group.in_order is not None
    assert group.in_order.warmup_workload == "bench/workloads/a.json"
    assert group.baseline.name == "ullm"
    assert "--max-num-seqs 16" in group.baseline.launch
    assert ULLM_RECORD in group.baseline.launch
    workload = load_workload(root / "bench/workloads/c.json")
    warmup = load_workload(root / group.in_order.warmup_workload).requests
    names = [s.name for s in group.servers_in_order]
    in_order(workload.requests, warmup[: group.warmup_per_chunk], names, group.in_order.blocks)


def test_the_c_groups_run_ullm_alone_and_attempt_mlx_lm_in_one_block() -> None:
    c, attempt = _m3("m3-c-c8"), _m3("m3-c-c8-mlx")
    assert c.engines == ()
    assert attempt.baseline == c.baseline
    [mlx] = attempt.engines
    assert mlx.name == "mlx-lm-batched-no-cache"
    assert MLX_NO_CACHE in mlx.launch
    assert attempt.in_order is not None
    assert attempt.in_order.blocks == 1


def test_a_recorded_pace_needs_an_in_order_plan() -> None:
    group = _group("per_chunk", "x", {})
    with pytest.raises(ValidationError, match="in_order"):
        Group.model_validate({**group, "pace": "recorded"})
    in_order = {"blocks": 2, "warmup_workload": "bench/workloads/a.json"}
    assert Group.model_validate({**group, "pace": "recorded", "in_order": in_order}).pace == (
        "recorded"
    )
    assert Group.model_validate(group).pace == "closed"


def test_load_any_tells_a_trace_from_a_dataset_workload(tmp_path: Path) -> None:
    assert isinstance(load_any(Path("bench/workloads/a.json")), Workload)
    trace = {
        "kind": "trace",
        "name": "D",
        "capture": {"agent": "a", "model": "m", "commit": "c", "tasks": ["t"], "script": "s"},
        "tokenizer": "fake",
        "chat_template_kwargs": {"enable_thinking": False},
        "requests": [
            {
                "id": "d-s1-t1",
                "session": 1,
                "turn": 1,
                "offset_s": 0.0,
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 256,
                "prompt_tokens": 9,
            }
        ],
    }
    path = tmp_path / "d.json"
    path.write_text(json.dumps(trace))
    assert isinstance(load_any(path), TraceWorkload)


def test_a_trace_out_of_arrival_order_is_refused() -> None:
    request = {
        "session": 1,
        "turn": 1,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 256,
        "prompt_tokens": 9,
    }
    with pytest.raises(ValidationError, match="arrival order"):
        TraceWorkload.model_validate(
            {
                "kind": "trace",
                "name": "D",
                "capture": {"agent": "a", "model": "m", "commit": "c", "tasks": [], "script": "s"},
                "tokenizer": "fake",
                "chat_template_kwargs": {},
                "requests": [
                    {**request, "id": "b", "offset_s": 1.0},
                    {**request, "id": "a", "offset_s": 0.5},
                ],
            }
        )


def test_the_workload_d_group_replays_the_trace_with_the_cache_on_against_it_off() -> None:
    root = Path(__file__).parents[2]
    group = _m3("m6-d")
    assert group.pace == "recorded"
    assert group.servers == "per_chunk"  # every block starts with a cold cache
    assert group.in_order is not None
    assert group.in_order.warmup_workload == "bench/workloads/a.json"
    assert group.baseline.name == "ullm-cache-off"
    assert "--prefix-cache off" in group.baseline.launch
    [on] = group.engines
    assert on.name == "ullm-cache-on"
    assert "--prefix-cache on" in on.launch
    for ullm in (group.baseline, on):
        assert "--max-num-seqs 16" in ullm.launch
        assert ULLM_RECORD in ullm.launch
    workload = load_any(root / "bench/workloads/d.json")
    assert isinstance(workload, TraceWorkload)
    warmup = load_workload(root / group.in_order.warmup_workload).requests
    names = [s.name for s in group.servers_in_order]
    in_order(workload.requests, warmup[: group.warmup_per_chunk], names, group.in_order.blocks)


def test_an_open_pace_needs_a_rate_and_no_other_pace_takes_one() -> None:
    group = _group("per_chunk", "x", {})
    with pytest.raises(ValidationError, match="rate_per_s"):
        Group.model_validate({**group, "pace": "open"})
    with pytest.raises(ValidationError, match="rate_per_s"):
        Group.model_validate({**group, "rate_per_s": 2.0})
    with pytest.raises(ValidationError, match="rate_per_s"):
        Group.model_validate({**group, "pace": "open", "rate_per_s": 0})
    assert Group.model_validate({**group, "pace": "open", "rate_per_s": 2.0}).rate_per_s == 2.0


def test_a_group_names_a_registry_model_and_defaults_to_the_default_one() -> None:
    group = _group("per_chunk", "x", {})
    assert Group.model_validate(group).model == DEFAULT_MODEL.key
    assert Group.model_validate({**group, "model": "qwen3-1.7b-bf16"}).model == "qwen3-1.7b-bf16"
    with pytest.raises(ValidationError, match="qwen9"):
        Group.model_validate({**group, "model": "qwen9"})


def test_an_engine_polls_health_unless_it_names_another_path() -> None:
    group = _group("per_chunk", "x", {})
    assert Group.model_validate(group).baseline.health == "/health"
    spec = {"name": "base", "launch": "x", "model": None, "footprint_gb": 1.0, "health": "/"}
    assert Group.model_validate({**group, "baseline": spec}).twin.health == "/"


@pytest.mark.parametrize(
    "path", sorted((Path(__file__).parents[2] / "bench/results").rglob("group.json")), ids=str
)
def test_every_committed_session_group_still_loads(path: Path) -> None:
    # Committed evidence is never rewritten (decision 0055): the schema must still read it.
    Group.model_validate_json(path.read_text())


M7_A = ["ullm", "mlx-lm-batched", "vllm-mlx", "vllm-metal", "ollama"]


def _m7_a(concurrency: int) -> Group:
    path = Path(__file__).parents[2] / "bench" / "groups" / f"m7-a-c{concurrency}.json"
    return Group.model_validate_json(path.read_text())


def test_every_m7_group_runs_qwen3_1_7b_4bit() -> None:
    # Decision 0055 item 11: the matrix runs on the 4-bit weights.
    paths = sorted((Path(__file__).parents[2] / "bench" / "groups").glob("m7-*.json"))
    assert len(paths) == 16
    for path in paths:
        assert Group.model_validate_json(path.read_text()).model == "qwen3-1.7b-4bit", path.name


@pytest.mark.parametrize("concurrency", [1, 2, 4, 8, 16])
def test_each_m7_workload_a_group_runs_every_baseline_on_qwen3_1_7b(concurrency: int) -> None:
    # Decision 0055: workload A runs the B4 engines at c1 to c16 on Qwen3-1.7B.
    group = _m7_a(concurrency)
    assert group.model == "qwen3-1.7b-4bit"
    assert group.concurrency == concurrency
    engines = {e.name: e for e in (group.baseline, *group.engines)}
    assert "--model {model_key}" in engines["ullm"].launch
    assert engines["ollama"].model == "qwen3:1.7b-q4_K_M"
    assert engines["ollama"].health == "/"
    assert "OLLAMA_NUM_PARALLEL=16 OLLAMA_CONTEXT_LENGTH=2048" in engines["ollama"].launch
    assert engines["ollama"].extra_body == {"reasoning_effort": "none"}
    assert engines["ollama"].own_template
    assert not any(e.own_template for e in engines.values() if e.name != "ollama")
    assert "--max-model-len 8192" in engines["vllm-metal"].launch
    for name in ("vllm-mlx", "vllm-metal"):
        assert f"--project bench/baselines/{name} " in engines[name].launch
        assert "--max-num-seqs 16" in engines[name].launch


def test_the_baseline_may_not_render_its_own_template() -> None:
    group = _group("per_chunk", "x", {})
    spec = {"name": "base", "launch": "x", "model": None, "footprint_gb": 1.0}
    with pytest.raises(ValidationError, match="own template"):
        Group.model_validate({**group, "baseline": {**spec, "own_template": True}})
    other = {**spec, "name": "other", "own_template": True}
    assert Group.model_validate({**group, "engines": [other]}).engines[0].own_template


@pytest.mark.parametrize("concurrency", [1, 2, 4, 8])
def test_m7_workload_a_up_to_c8_runs_against_the_mlx_lm_baseline(concurrency: int) -> None:
    group = _m7_a(concurrency)
    assert group.baseline.name == "mlx-lm-batched-no-cache"
    sequential = ["mlx-lm-sequential-no-cache"] if concurrency == 1 else []
    assert [e.name for e in group.engines] == M7_A + sequential


def test_m7_workload_a_at_c16_runs_against_ullm_without_mlx_lm() -> None:
    # Decision 0055: at c16 the mlx-lm baseline swaps on 16 GB; mlx-lm-batched runs out of memory.
    group = _m7_a(16)
    assert group.baseline.name == "ullm"
    assert "--record {out}/{name}-{block}.jsonl.gz" in group.baseline.launch
    assert [e.name for e in group.engines] == ["vllm-mlx", "vllm-metal", "ollama"]


def test_every_m7_vllm_mlx_caps_its_metal_memory() -> None:
    # Decision 0055 item 11: at its default 0.90 it peaked at 12.0 GB and the Mac swapped.
    paths = sorted((Path(__file__).parents[2] / "bench" / "groups").glob("m7-*.json"))
    launches = [
        e.launch
        for p in paths
        for e in Group.model_validate_json(p.read_text()).engines
        if e.name == "vllm-mlx"
    ]
    assert len(launches) == 10
    assert all(launch.endswith("--gpu-memory-utilization 0.6") for launch in launches)


def test_every_m7_vllm_metal_gets_ullms_kv_pool() -> None:
    # Decision 0055 finding 16: by default it reserved a 9.99 GB pool, and the Mac swapped.
    paths = sorted((Path(__file__).parents[2] / "bench" / "groups").glob("m7-*.json"))
    launches = [
        e.launch
        for p in paths
        for e in Group.model_validate_json(p.read_text()).engines
        if e.name == "vllm-metal"
    ]
    assert len(launches) == 10
    pool = 40_960 * 114_688  # ullm's default pool: max_kv_slots tokens of Qwen3-1.7B KV
    assert all(launch.endswith(f"--kv-cache-memory-bytes {pool}") for launch in launches)


def test_m7_mlx_lm_caps_its_metal_memory_outside_the_closed_workload_a_table() -> None:
    # Decision 0055 finding 17: uncapped, mlx_lm.server cached up to 12.4 GB and the Mac swapped.
    # The closed workload A table ran uncapped at e9ad857 without swapping, and keeps its setup.
    paths = sorted((Path(__file__).parents[2] / "bench" / "groups").glob("m7-*.json"))
    launches = {
        (p.stem, e.launch)
        for p in paths
        for e in (lambda g: (g.baseline, *g.engines))(Group.model_validate_json(p.read_text()))
        if "scripts/mlx_lm_server.py" in e.launch
    }
    closed = {f"m7-a-c{c}" for c in (1, 2, 4, 8, 16)}
    capped = {(stem, launch) for stem, launch in launches if stem not in closed}
    assert {stem for stem, _ in capped} == {
        *(f"m7-a-r{i}" for i in range(1, 6)),
        *("m7-b-c8", "m7-b-c8-mlx-cache", "m7-c-c8-mlx", "m7-d-mlx"),
    }
    assert all(launch.endswith(" --gpu-memory-utilization 0.6") for _, launch in capped)
    assert not any("--gpu-memory-utilization" in launch for s, launch in launches if s in closed)


def test_m7_open_loop_groups_sweep_five_fractions_of_ullm_c16_rate() -> None:
    # Decision 0055: 0.25 to 1.25 times the 0.5675 requests/s that ullm reached at c16 in the
    # throttled 4-bit smoke.
    groups = [
        Group.model_validate_json(
            (Path(__file__).parents[2] / "bench" / "groups" / f"m7-a-r{i}.json").read_text()
        )
        for i in range(1, 6)
    ]
    assert [g.rate_per_s for g in groups] == [0.142, 0.284, 0.426, 0.568, 0.709]
    c8 = _m7_a(8)
    for g in groups:
        assert g.pace == "open"
        assert g.prompts_per_chunk == 24
        # mlx-lm-batched ran out of memory in the 0.411/s and 0.514/s smokes, and on 4-bit when
        # an open loop queued past 16 (decision 0055 finding 17).
        dropped = {"mlx-lm-batched"}
        # Decision 0055 finding 17: an open loop queues past 16, and mlx_lm.server decodes
        # 32 at once by default; every other engine decodes at most 16.
        capped = {"mlx-lm-batched-no-cache"}
        cap = " --decode-concurrency 16 --gpu-memory-utilization 0.6"
        assert [(e.name, e.launch) for e in (g.baseline, *g.engines)] == [
            (e.name, e.launch + (cap if e.name in capped else ""))
            for e in (c8.baseline, *c8.engines)
            if e.name not in dropped
        ]
