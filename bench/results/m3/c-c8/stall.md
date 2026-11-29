# Prefill stall: m3-c-c8, concurrency 8, VALID

The long prompt is `c-016`, 7,914 prompt tokens. A decoder is a row with a gap between two stream chunks that overlaps the long prompt's wait, from its send to its first chunk. Its stall is the longest such gap. The usual gap is the decoders' median gap outside the wait. Chunks, not tokens: the detokenizer can hold a token back. Each cell is the median over a regime's blocks [lowest, highest]; times in ms. Transition blocks are in no summary row.

| Engine | Regime | Blocks | Long prompt TTFT | Decoders | Longest decoder gap | Usual gap | Long prefill step |
|---|---|---|---|---|---|---|---|
| ullm | Sustained | 5 | 7631 [7279, 8416] | 7 [7, 7] | 7189 [6855, 7937] | 21 [20, 23] | 7009 [6655, 7768] |
| ullm-twin | Sustained | 5 | 7295 [6792, 7414] | 7 [7, 7] | 6853 [6426, 7023] | 21 [18, 22] | 6674 [6233, 6794] |

## Each block

| Block | Regime | Engine | Long prompt TTFT | Decoders | Longest gap | Usual gap | Long prefill step |
|---|---|---|---|---|---|---|---|
| 0 | Transition | ullm | 5566 | 7 | 5410 [5410, 5410] | 19 [19, 19] | 5005 |
| 1 | Sustained | ullm | 8241 | 7 | 7841 [7841, 7841] | 22 [22, 22] | 7632 |
| 2 | Sustained | ullm | 7631 | 7 | 7189 [7189, 7189] | 20 [20, 20] | 7009 |
| 3 | Sustained | ullm | 7279 | 7 | 6855 [6855, 6855] | 21 [21, 21] | 6655 |
| 4 | Sustained | ullm | 7399 | 7 | 6963 [6963, 6963] | 21 [21, 21] | 6780 |
| 5 | Sustained | ullm | 8416 | 7 | 7937 [7937, 7937] | 23 [23, 23] | 7768 |
| 0 | Transition | ullm-twin | 5812 | 7 | 5461 [5461, 5461] | 18 [18, 18] | 5261 |
| 1 | Sustained | ullm-twin | 6792 | 7 | 6426 [6426, 6426] | 18 [18, 18] | 6233 |
| 2 | Sustained | ullm-twin | 7414 | 7 | 6997 [6997, 6997] | 22 [22, 22] | 6794 |
| 3 | Sustained | ullm-twin | 7360 | 7 | 7023 [7023, 7023] | 21 [21, 21] | 6736 |
| 4 | Sustained | ullm-twin | 7295 | 7 | 6853 [6853, 6853] | 21 [21, 21] | 6674 |
| 5 | Sustained | ullm-twin | 7236 | 7 | 6788 [6788, 6788] | 21 [21, 21] | 6616 |
