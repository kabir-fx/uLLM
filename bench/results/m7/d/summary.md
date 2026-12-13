# VALID: m7-d, concurrency 8

- Baseline `ullm-cache-off` and its twin; engines `ullm-cache-on`. One server per chunk.
- The whole workload in file order and 8 warm-up requests from `bench/workloads/a.json` a chunk; settle 600 s; seed 0.
- Commit `39a5add98eda`. Apple M4, 10 cores, 16 GB, macOS 27.2.1; mlx 0.32.4, mlx-lm 0.32.2. At the start: AC True, battery 80%, Low Power Mode False. Over 10 probes: charging in 0, lid open in 10.

## Gates

- **Conditions**: passed. 9549 clock samples, 10 probes on AC.
- **Liveness**: passed. 3 of 3 blocks, ended completed; 0 of 270 requests failed; 0 prompt lengths differ.
- **Memory**: passed. peak GB of limit: ullm-cache-off 8.6/13, ullm-cache-off-twin 8.6/13, ullm-cache-on 7.9/14; swap never grew.
- **Twin**: passed. no Peak or Sustained block.

## Regimes

Peak 0, Sustained 0, Transition 3 blocks. Transition blocks are in raw.jsonl and in no table.
