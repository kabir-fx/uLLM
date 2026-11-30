# M6-T2: Tool-call eval across the three quantizations

**State:** DONE at `4cfdabd`. Type `/ship` to open the pull request.
**Decision record:** [0047](../decisions/0047-tool-call-eval.md) (the full design, for agents) · **Spec:** roadmap M6-T2 (Q6, Q5)

## The goal

The quantization table gets a tool-call row: the share of replies whose calls parse and match the declared schema. The row has bf16, 8-bit and 4-bit, from new runs of all three at one commit.

## The problem

- Q6 asks for the share of tool calls that parse and match the declared schema. Nothing measures it now.
- `EvalResult.tool_calls` is `None` (decision 0036, point 9). Decision 0040 says M6-T2 adds the row with new runs of all three.
- The table refuses runs from two commits (decision 0040). So the GSM8K and perplexity rows run again too.
- The server checks a call's name and its required arguments only (decision 0044). It does not check types or enums.
- Rule 7: every figure in the table comes from a committed run.

## How it works

```
evals/datasets/bfcl/  (600 items, Apache 2.0, unchanged bytes)
   │  evals.data.bfcl(): BFCL's own conversion to OpenAI tools
   ▼
evals.tool_calls ── one request at a time, tools in the request ──► ullm serve --max-num-seqs 1
   │  each reply: no call, a malformed block, a call off the schema, or valid
   ▼
evals.run ── result.json gets tool_calls, tool_items.jsonl gets one line per item
   ▼
make evals-quant ──► evals/results/m6/t2-qwen3-0.6b-{bf16,8bit,4bit}/ ──► evals.table ──► README.md
```

1. `evals/datasets/bfcl/`: the `simple_python` (400 items) and `multiple` (200 items) files of BFCL v4, byte for byte, with the license.
2. `evals/data.py`, `bfcl`: loads the items and converts each tool with BFCL's `convert_to_tool` for OpenAI endpoints. A dot in a name becomes `_`, and `dict` becomes `object`. BFCL also adds a "Python 3 syntax" hint to each description. The eval does not add it.
3. `evals/tool_calls.py`: asks the server each item with its tools, greedy, thinking off. It puts each reply in one outcome.
4. `evals/run.py`: runs the tool-call part after GSM8K and writes its results.
5. `evals/table.py`: adds the tool-call rows and reads the new runs.

## What you get at the end

You run `make evals-quant` on AC power, with the Mac idle. It writes three new runs, and the README table shows the new rows.

What you do not get yet:

- A check that the call answers the question. Q6 asks for validity only.
- Structured output and its eval: M6-T3.

## Where this puts the project

```
M6  T1 █  T2 ▓  T3 ░  T4 ░  T5 ░
```

## Choices the agent made

You chose BFCL `simple_python` and `multiple`, a new run of the whole table, and that you run it. You can still change the choices below before `/ship`:

- A reply with no call counts as a failure. Every BFCL item in these two files expects one call.
- A reply passes only when every call in it is valid. A second call that is off the schema fails the reply.
- The cap is the GSM8K cap, 512 tokens. One cap keeps the setup smaller.

## What can go wrong

- BFCL's conversion leaves some nested types as they are. A test checks that all 600 converted schemas are valid JSON Schema.
- The 600 requests make each model's run longer. The run records its wall time in `result.json`.

## Words

| Word | Meaning |
|---|---|
| BFCL | The Berkeley Function Calling Leaderboard, a public set of tool-call tasks. |
| off the schema | A call that parses, but its arguments break the tool's JSON Schema. |

## Result

The slice is DONE. The proof says VERIFIED at `20c9964`. The review says READY at `4cfdabd`, after a fix to the decision record. `make ci` passed at `20c9964`.

The table now has these rows. They come from your runs at `81379bf` on AC power.

| Qwen3-0.6B | bf16 | 8-bit | 4-bit |
|---|---|---|---|
| BFCL tool calls valid, 600 items | 94.0% ± 1.0 | 94.3% ± 0.9 | 71.7% ± 1.8 |
| No call / malformed / off the schema | 31 / 2 / 3 | 29 / 2 / 3 | 164 / 4 / 2 |

The verifier checked eight claims on the real server and the real data:

- The BFCL copies are byte-identical to the upstream files.
- The real server accepts all 600 tool lists.
- 46 replies from a fresh 4-bit server equal the committed replies.
- The verifier labelled all 1,800 committed replies with its own validator, and every label agreed.
- The verifier broke the schema check on a copy, and its check failed. The restored copy passed.

The reviewer found two Required items:

- BFCL adds a "Python 3 syntax" hint to each description. The eval does not. You chose to record this in decision 0047 and not to run again.
- The task was not ticked. The agent ticked it after the verdicts.

Changes against the plan:

- The first run had Safari open, and the second run used battery power. You ran a third time on AC power. All three runs gave the same scores.
- The server footprint doubled against M4-T2. The prefix cache keeps the KV of each prompt. You chose to keep the default and add a note to the table.
- bf16 gives 61.0 output tok/s against 68.5 in M4-T2. The agent did not measure the cause.
- Main's router took decision 0045, and M5-T2's open pull request holds 0046, so this record is 0047.

Each model's 200 GSM8K replies equal the M4-T2 replies, byte for byte.

Read these yourself:

- `evals/tool_calls.py:21`: which outcome wins when a reply has a valid call and a malformed block.
- `evals/data.py:93`: the port of BFCL's type conversion.
- `evals/table.py:125`: the table note about the prefix cache.
