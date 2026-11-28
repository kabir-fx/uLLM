"""Throwaway: does a re-prefilled sequence continue with mlx-lm's greedy tokens (batch 1)?"""
import json, sys
from ullm.models import DEFAULT_MODEL
from ullm.runner.mlx_runner import load_mlx, MLXRunner
from ullm.runner.base import PrefillPlan, DecodePlan, SamplingParams
from scripts.make_goldens import golden_path

G = SamplingParams(temperature=0.0, top_p=1.0, top_k=0, seed=None)
runner0, _ = load_mlx(DEFAULT_MODEL)
cases = json.loads(golden_path(DEFAULT_MODEL).read_text())["cases"]
N = int(sys.argv[1]) if len(sys.argv) > 1 else 64
BS = 16
tbl = lambda n: tuple(range(-(-n // BS)))

def run(kv, P, k, mode):
    r = MLXRunner(runner0.model, runner0.info(), kv=kv)
    r.add(0, G)
    out = list(r.execute(PrefillPlan(0, tuple(P), 0, tbl(len(P)))).tokens)
    held = len(P)
    while len(out) < N:
        if len(out) == k and mode != "none":
            ctx = tuple(P) + tuple(out)  # held == len(ctx) - 1
            full = (held // BS) if mode == "hit" else 0
            freed = tuple(range(full, len(tbl(held))))
            r.release(0, freed if mode == "hit" else tbl(held))
            r.add(0, G)
            start = full * BS
            out += r.execute(PrefillPlan(0, ctx[start:], start, tbl(len(ctx)))).tokens
            held = len(ctx)
            continue
        held += 1
        out += r.execute(DecodePlan((0,), (out[-1],), (tbl(held),))).tokens
    return out

res = {}
for c in cases:
    P, want = c["prompt_ids"], c["tokens"][:N]
    base = run("blocks", P, -1, "none")
    assert base == want[: len(base)] or True
    for mode, kv in (("recompute", "blocks"), ("recompute", "contiguous"), ("hit", "blocks")):
        for k in (1, 3, 8, 17, 33, 50):
            if k >= N: continue
            got = run(kv, P, k, mode)
            d = next((i for i, (a, b) in enumerate(zip(got, want)) if a != b), None)
            res.setdefault((mode, kv), []).append((c["id"], k, d, base == want))
            if d is not None:
                print(f"{c['id']:>12} {mode:9} {kv:10} k={k:2} differs at {d} (margin {c['top2_margins'][d]:.4f}) base_ok={base==want}", flush=True)
for key, v in res.items():
    print(key, "exact", sum(d is None for *_, d, _ in v), "of", len(v))
