# Prefill stall: m3-c-c8-mlx, concurrency 8, DISCARDED

The long prompt is `c-016`, 7,914 prompt tokens. A decoder is a row with a gap between two stream chunks that overlaps the long prompt's wait, from its send to its first chunk. Its stall is the longest such gap. The usual gap is the decoders' median gap outside the wait. Chunks, not tokens: the detokenizer can hold a token back. Each cell is the median over a regime's blocks [lowest, highest]; times in ms. Transition blocks are in no summary row.

| Engine | Regime | Blocks | Long prompt TTFT | Decoders | Longest decoder gap | Usual gap | Long prefill step |
|---|---|---|---|---|---|---|---|
| ullm | Sustained | 1 | 7259 [7259, 7259] | 7 [7, 7] | 6828 [6828, 6828] | 20 [20, 20] | 6646 [6646, 6646] |
| ullm-twin | Sustained | 1 | 7332 [7332, 7332] | 7 [7, 7] | 6917 [6917, 6917] | 20 [20, 20] | 6735 [6735, 6735] |

## Each block

| Block | Regime | Engine | Long prompt TTFT | Decoders | Longest gap | Usual gap | Long prefill step |
|---|---|---|---|---|---|---|---|
| 0 | Sustained | ullm | 7259 | 7 | 6828 [6828, 6828] | 20 [20, 20] | 6646 |
| 0 | Sustained | ullm-twin | 7332 | 7 | 6917 [6917, 6917] | 20 [20, 20] | 6735 |
| 0 | Sustained | mlx-lm-batched-no-cache | 37 of 48 requests failed | | | | |
