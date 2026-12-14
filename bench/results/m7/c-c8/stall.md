# Prefill stall: m7-c-c8, concurrency 8, VALID

The long prompt is `c-016`, 7,914 prompt tokens. A decoder is a row with a gap between two stream chunks that overlaps the long prompt's wait, from its send to its first chunk. Its stall is the longest such gap. The usual gap is the decoders' median gap outside the wait. Chunks, not tokens: the detokenizer can hold a token back. Each cell is the median over a regime's blocks [lowest, highest]; times in ms. Transition blocks are in no summary row.

| Engine | Regime | Blocks | Long prompt TTFT | Decoders | Longest decoder gap | Usual gap | Long prefill step |
|---|---|---|---|---|---|---|---|
| ullm | Sustained | 5 | 17474 [17017, 18005] | 7 [7, 7] | 13666 [13310, 14071] | 40 [39, 42] | 13480 [13133, 13887] |
| ullm-twin | Sustained | 5 | 17330 [14802, 17675] | 7 [7, 7] | 13545 [11630, 13842] | 40 [34, 41] | 13354 [11447, 13652] |

## Each block

| Block | Regime | Engine | Long prompt TTFT | Decoders | Longest gap | Usual gap | Long prefill step |
|---|---|---|---|---|---|---|---|
| 0 | Transition | ullm | 13669 | 7 | 10604 [10604, 10604] | 33 [33, 33] | 10413 |
| 1 | Sustained | ullm | 17211 | 7 | 13482 [13482, 13482] | 40 [40, 40] | 13300 |
| 2 | Sustained | ullm | 17017 | 7 | 13310 [13310, 13310] | 39 [39, 39] | 13133 |
| 3 | Sustained | ullm | 17474 | 7 | 13709 [13709, 13709] | 40 [40, 40] | 13518 |
| 4 | Sustained | ullm | 17481 | 7 | 13666 [13666, 13666] | 40 [40, 40] | 13480 |
| 5 | Sustained | ullm | 18005 | 7 | 14071 [14071, 14071] | 42 [42, 42] | 13887 |
| 0 | Transition | ullm-twin | 13969 | 7 | 10908 [10908, 10908] | 33 [33, 33] | 10718 |
| 1 | Sustained | ullm-twin | 14802 | 7 | 11630 [11630, 11630] | 34 [34, 34] | 11447 |
| 2 | Sustained | ullm-twin | 17196 | 7 | 13471 [13471, 13471] | 39 [39, 39] | 13288 |
| 3 | Sustained | ullm-twin | 17330 | 7 | 13545 [13545, 13545] | 40 [40, 40] | 13354 |
| 4 | Sustained | ullm-twin | 17608 | 7 | 13745 [13745, 13745] | 40 [40, 40] | 13576 |
| 5 | Sustained | ullm-twin | 17675 | 7 | 13842 [13842, 13842] | 41 [41, 41] | 13652 |
