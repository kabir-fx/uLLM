# KV layouts on the real model (E9)

- `qwen3-0.6b-bf16`, greedy decode, 5 warm-up steps then 48 timed steps, 5 rounds. Row i of a cell holds context - i tokens, so every row count above one is padded and uses the array mask. Each time is the median over rounds of each round's value, [lowest, highest] round.
- Commit `0aed4c2e1d63`. Apple M4, 16 GB, macOS 27.2.1. AC True, Low Power Mode False. Not a B5 session: it compares layouts on one machine, each sample in a fresh process.

## Decode step, mean ms over the timed steps

### Context 1024

| Rows | Context | E7 | A | A2 | B | A / E7 | A2 / E7 | B / E7 |
|---|---|---|---|---|---|---|---|---|
| 4 | 1024 | 18.37 [17.92, 18.63] | 46.39 [44.26, 48.00] | 50.00 [44.41, 52.96] | 18.33 [18.28, 18.51] | 2.53 | 2.72 | 1.00 |
| 8 | 1024 | 26.79 [25.86, 27.74] | 96.60 [87.86, 101.38] | 91.19 [86.58, 95.97] | 24.09 [23.87, 26.05] | 3.61 | 3.40 | 0.90 |

### Context 2048

| Rows | Context | E7 | A | A2 | B | A / E7 | A2 / E7 | B / E7 |
|---|---|---|---|---|---|---|---|---|
| 4 | 2048 | 23.26 [23.10, 26.81] | 81.59 [78.88, 84.33] | 94.27 [92.79, 98.52] | 22.99 [22.97, 23.20] | 3.51 | 4.05 | 0.99 |
| 8 | 2048 | 33.85 [33.64, 40.36] | 166.06 [150.98, 173.47] | 167.99 [160.10, 175.91] | 44.27 [39.93, 49.17] | 4.91 | 4.96 | 1.31 |

### Context 3328

| Rows | Context | E7 | A | A2 | B | A / E7 | A2 / E7 | B / E7 |
|---|---|---|---|---|---|---|---|---|
| 4 | 3328 | 29.06 [28.84, 29.35] | 121.48 [114.69, 127.61] | 135.89 [132.70, 142.15] | 30.47 [29.36, 31.09] | 4.18 | 4.68 | 1.05 |

## Decode step, median ms

| Rows | Context | E7 | A | A2 | B |
|---|---|---|---|---|---|
| 4 | 1024 | 18.34 [17.92, 18.58] | 45.95 [43.72, 48.51] | 46.54 [44.11, 47.15] | 18.28 [18.26, 18.48] |
| 8 | 1024 | 26.45 [25.63, 27.81] | 100.13 [83.96, 102.63] | 86.94 [86.18, 91.97] | 23.78 [23.66, 26.57] |
| 4 | 2048 | 23.22 [23.10, 27.06] | 75.97 [74.34, 77.37] | 80.07 [79.71, 81.67] | 22.92 [22.86, 23.07] |
| 8 | 2048 | 33.84 [33.25, 36.28] | 162.22 [148.81, 167.24] | 159.98 [151.59, 175.11] | 35.67 [33.76, 37.33] |
| 4 | 3328 | 28.99 [28.61, 29.29] | 118.55 [115.96, 123.26] | 125.13 [119.12, 134.12] | 29.11 [28.68, 29.22] |

## Memory, MiB

Held: active memory of the KV once built. Peak: the highest active memory above the base while decoding, which adds activations and each step's gathered batch.

| Rows | Context | E7 held | A held | A2 held | B held | E7 peak | A peak | A2 peak | B peak |
|---|---|---|---|---|---|---|---|---|---|
| 4 | 1024 | 584 | 448 | 4032 | 1003 | 584 | 547 | 4177 | 1034 |
| 8 | 1024 | 1150 | 896 | 4033 | 2004 | 1150 | 1037 | 4254 | 2064 |
| 4 | 2048 | 1036 | 896 | 4033 | 1899 | 1036 | 1061 | 4248 | 1929 |
| 8 | 2048 | 2032 | 1792 | 4034 | 3796 | 2032 | 2012 | 4463 | 3853 |
| 4 | 3328 | 1575 | 1456 | 4034 | 3019 | 1575 | 1703 | 4379 | 3050 |

## Membership changes, ms

Join: one row of the cell's shortest length joins the other rows. E7 copies it from its prefill batch, B gathers it from its blocks first. Leave: the batch repacks without its last row, the same for E7 and B.

| Rows after join | Context | E7 join | B join | Leave |
|---|---|---|---|---|
| 4 | 1024 | 22.71 [22.58, 22.89] | 28.47 [27.73, 29.63] | 17.11 [17.04, 17.26] |
| 8 | 1024 | 46.42 [45.90, 48.00] | 50.57 [50.36, 51.37] | 40.18 [40.09, 40.55] |
| 4 | 2048 | 41.39 [41.27, 43.50] | 50.57 [50.28, 55.84] | 31.70 [31.61, 32.69] |
| 8 | 2048 | 84.24 [83.46, 84.35] | 96.69 [92.35, 98.35] | 75.03 [74.03, 79.27] |
| 4 | 3328 | 66.33 [66.05, 66.50] | 80.72 [79.65, 88.52] | 52.30 [51.28, 53.58] |

## Candidate C: attention alone, ms per decode step

Every layer's attention for one decode token per row, random bf16 K and V. Fused: `mx.fast.scaled_dot_product_attention` over each row's prefix and tail, the prefix copied into every row, with no padding. Manual: the same context as one segment through matmul and log-sum-exp. Split: the shared prefix read once for every row, merged with each row's tail.

| Prefix | Rows | Tail | Fused | Manual | Split | Split - fused | Max abs diff |
|---|---|---|---|---|---|---|---|
| 3072 | 8 | 256 | 43.54 [43.16, 43.99] | 158.88 [137.40, 167.46] | 45.97 [43.09, 60.20] | +2.43 | 0.0010 |

## Tokens

At one row every candidate gave E7's greedy tokens in every round (the script refuses a round otherwise). Above one row, cells whose tokens differed from E7's: none.
