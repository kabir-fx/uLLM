# DISCARDED: m7-c-c8-mlx, concurrency 8

- Baseline `ullm` and its twin; engines `mlx-lm-batched-no-cache`. One server per chunk.
- The whole workload in file order and 8 warm-up requests from `bench/workloads/a.json` a chunk; settle 0 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 4 probes: charging in 0, lid open in 4.

## Gates

- **Conditions**: passed. 191 clock samples, 4 probes on AC.
- **Liveness**: FAILED. 0 of 1 blocks, ended failed request; 38 of 168 requests failed; 0 prompt lengths differ.
- **Memory**: FAILED. swap grew 805.62 MB above the first probe's.
- **Twin**: passed. no Peak or Sustained block.

## Regimes

Peak 0, Sustained 0, Transition 1 blocks. Transition blocks are in raw.jsonl and in no table.
