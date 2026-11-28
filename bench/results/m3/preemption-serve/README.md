# Preemption on the real model at the smallest pool (decision 0038)

Run by the M3-T6 verifier at commit `f404e56`, Apple M4, on battery, Qwen3-0.6B bf16.

    uv run ullm serve --kv-pool-gib 4.375 --max-kv-slots 163840 --max-num-seqs 16 --port 8132
    uv run python bench/results/m3/preemption-serve/load.py 8132   # cache-on.txt

and the same with `--prefix-cache off` on port 8133 (`cache-off.txt`). `load.py` sends 16
concurrent greedy chats of 5,501 to 6,207 prompt tokens with `max_tokens` 300. Each line is
`index status (prompt_tokens, completion_tokens, prompt_tokens_details, finish_reason)`,
then the `/metrics` lines and `/health`. Both runs: all 16 replies 200 with 300 tokens,
`ullm_preemptions_total 1.0`, no block in use afterwards.
