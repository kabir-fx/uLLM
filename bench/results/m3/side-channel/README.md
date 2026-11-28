# The prefix-cache side channel, with and without the cache salt (decision 0039)

Run at commit `7fed3d0`, Apple M4, on AC power, Qwen3-0.6B bf16, `ullm serve` with its defaults
(prefix cache on, 2,560 blocks). `env.json` says `dirty: true` only because of the untracked
`.keel/` directory, which holds no project file.

    uv run ullm serve --port 8000
    uv run python -m scripts.side_channel --port 8000 --out bench/results/m3/side-channel

`scripts/side_channel.py` sends one request at a time, seed 0. For each secret length (32, 256
and 1,024 one-token words) and each condition, the attacker first calibrates 10 pairs in its
own namespace (a fresh prefix, then the same prefix), then runs 40 trials, 20 of them with the
victim's secret. `raw.jsonl` has one line per attacker request: `kind` is `miss` or `hit` for
calibration and `probe` for a trial; `positive` says whether the victim sent that prefix.
Victim requests are not recorded. `summary.md` is the script's table: each guess's accuracy
with a Wilson 95% interval, the attacker's TTFT threshold, and the median TTFT of the probes.

Prompts are the secret plus 22 or 23 template and question tokens (53 to 55, 277 to 279 and
1,045 to 1,047 prompt tokens). With no salt or the same salt, every probe of a sent secret
reported `cached_tokens` 32, 256 or 1,024: the full 16-token blocks of the prefix it shared with the victim, template tokens and secret together, rounded down to a block. With different salts, every probe
reported 0, so the attacker guesses "not sent" each time and is right on the 20 trials it was
not sent. The `hit` lines of that condition report hits because they are the attacker's own
calibration, in its own namespace.
