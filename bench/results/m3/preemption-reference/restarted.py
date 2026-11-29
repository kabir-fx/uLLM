"""Throwaway: is "mlx-lm restarted from the preempted context" an exact reference at batch 1?"""
import json, sys
from importlib import import_module
import mlx.core as mx
from mlx_lm.models.cache import make_prompt_cache, trim_prompt_cache
from ullm.models import DEFAULT_MODEL
from ullm.runner.mlx_runner import load_mlx
from scripts.make_goldens import golden_path, reference
sys.argv += ["64"]
exp = {}
exec(open(sys.argv[0].replace("restarted", "plain")).read().split("res = {}")[0], exp)
run, model = exp["run"], exp["runner0"].model
_, tok = load_mlx(DEFAULT_MODEL)
N, BS = 64, 16
gen = import_module("mlx_lm.generate").generate_step

def ref_from_cache(P, out, k):
    ctx = list(P) + list(out[:k])
    held = len(ctx) - 1
    full = held // BS
    cache = make_prompt_cache(model)
    model(mx.array(P[:-1])[None], cache=cache)
    for t in [P[-1], *out[: k - 1]]:
        model(mx.array([[t]]), cache=cache)
    trim_prompt_cache(cache, held - full * BS)
    toks = []
    for t, _ in gen(mx.array(ctx[full * BS :]), model, max_tokens=N - k, prompt_cache=cache):
        toks.append(int(t))
        if toks[-1] in tok.wrapped.eos_token_ids: break
    return toks

tot = {"recompute": [0, 0], "hit": [0, 0]}
for c in exp["cases"]:
    P = c["prompt_ids"]
    for k in (1, 3, 8, 17, 33, 50):
        for mode in ("recompute", "hit"):
            got = run("blocks", P, k, mode)
            if len(got) <= k: continue
            if mode == "recompute":
                want = reference(model, tok.wrapped, list(P) + got[:k], N - k)[0]
            else:
                want = ref_from_cache(P, got, k)
            cont = got[k:][: len(want)]
            ok = cont == want
            tot[mode][0] += ok; tot[mode][1] += 1
            if not ok:
                d = next(i for i, (a, b) in enumerate(zip(cont, want)) if a != b)
                print(c["id"], mode, "k", k, "differs at", k + d, flush=True)
print(tot)
