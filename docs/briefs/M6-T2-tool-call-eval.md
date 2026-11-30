# M6-T2: Tool-call eval across the three quantizations

**State:** in build. You run `make evals-quant` on AC power when the code is ready.
**Decision record:** [0045](../decisions/0045-tool-call-eval.md) (the full design, for agents) · **Spec:** roadmap M6-T2 (Q6, Q5)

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
