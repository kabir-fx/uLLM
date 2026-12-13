# DISCARDED: m7-b-c8-mlx-cache, concurrency 8

- Baseline `ullm-cache-off` and its twin; engines `mlx-lm-batched`. One server per chunk.
- 24 prompts and 8 warm-up requests a chunk; settle 0 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 4 probes: charging in 0, lid open in 4.

## Gates

- **Conditions**: passed. 434 clock samples, 4 probes on AC.
- **Liveness**: FAILED. 0 of 10 blocks, ended failed request; 28 of 96 requests failed; 0 prompt lengths differ.
- **Memory**: FAILED. swap grew 147.31 MB above the first probe's.
- **Twin**: passed. no Peak or Sustained block.

## Regimes

Peak 0, Sustained 0, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.
