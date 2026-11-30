# 0045: Tool-call validity on BFCL through `ullm serve`, in the quantization table

**Status:** accepted · **Task:** M6-T2 (Q6, Q5)

## Context

Q6 asks for the share of tool calls that parse and match the declared schema. Q5 puts tool-call validity beside perplexity and exact match for bf16, 8-bit and 4-bit. Decision 0036 left `EvalResult.tool_calls` as `None` for this task. Decision 0040 said this task adds a tool-call row with new runs of all three, and its table refuses runs from two commits. Decision 0044's server parses `<tool_call>` blocks: a call becomes `tool_calls` only with a declared name and every required argument, and a block that fails reaches the client as content. The server does not check types, enums or nesting.

## Decision

1. **Dataset** (the author's choice): BFCL v4 `simple_python` (400 items, one tool each) and `multiple` (200 items, two to four tools), byte for byte at gorilla commit `6ea5797`, Apache 2.0, in `evals/datasets/bfcl/`. `evals.data.bfcl` checks their sha256 like the other datasets. Each item sends its one user turn. The `possible_answer` files are not copied: Q6 measures validity, not the answer.
2. **Conversion:** `evals.data.openai_tool` ports BFCL's `convert_to_tool` for `ModelStyle.OPENAI_COMPLETIONS` at that commit, read from `bfcl_eval/model_handler/utils.py` and `bfcl_eval/constants/type_mappings.py`. A dot in a name becomes `_` (the server's name pattern refuses dots), BFCL's types become JSON Schema types through `GORILLA_TO_OPENAPI`, a `float` gets `format: float` and " This is a float type value." in its description, and nested types convert only to the depths BFCL converts them. No item has a `response` field. A test holds every converted schema valid under Draft 2020-12 and every name valid for the server.
3. **Requests:** one at a time through `ullm serve --max-num-seqs 1`, as in 0036, with the item's tools, `tool_choice` left at `auto`, greedy, `chat_template_kwargs` `{"enable_thinking": false}`, and the GSM8K cap of 512 tokens. No system prompt: the template writes the tools into its own system turn.
4. **Outcome of a reply** (`evals.tool_calls.outcome`), first match wins:
   - a block the server returned as content: the reason `ullm.server.tools.ToolCallParser` gives when run again on the content (`invalid_json`, `unknown_tool`, `missing_argument`, `unclosed`). This holds even beside a valid call.
   - no call: `no_call`. Every item in both files expects a call, so it is a failure.
   - a call whose `arguments` break its tool's schema under `jsonschema` 4.26.0's `Draft202012Validator`: `off_schema`, with each error message kept. One such call fails the reply.
   - else `valid`.
   Under Draft 2020-12, `5.0` is an integer.
5. **The score** is valid replies over items. `ToolCallValidity` keeps every outcome's count, zeros included, the output tokens and the wall time. `tool_items.jsonl` keeps each reply's calls, content and errors.
6. **One run, two servers:** `evals.run` runs the tool-call part after GSM8K, against a new `ullm serve` process, so the GSM8K footprint in the table stays the GSM8K run's. Both parts append to `server.log`. `jsonschema` is already a pinned dev dependency, and the evals run in the dev environment.
7. **New runs of the whole table** (the author's choice): `make evals-quant` writes `evals/results/m6/t2-qwen3-0.6b-{bf16,8bit,4bit}/` under 0040's conditions, and `evals.table` reads them. The M4-T2 runs stay committed as the record behind claims row 50.

## Alternatives considered

- **BFCL `simple_python` alone, first 200 items.** It matches the GSM8K size but drops the tool choice of `multiple`, and its standard error is near 3.5 points against near 2 at 600. Lost on 1.
- **A hand-written set.** It needs no conversion, but nobody else measured it, and writing it risks tuning to the model. Lost on 1.
- **Score argument correctness from `possible_answer`.** Q6 asks for validity. It is a larger scorer for a question the spec does not ask.
- **A separate tool-call table with its own runs.** Faster, but the quantization results then live in two tables at two commits. Lost on 7.
- **One server for both parts.** It saves one model load, but the footprint would mix both parts. Lost on 6.

## Consequences

- A change to the dataset, the conversion, the cap, the outcome rules or `jsonschema` changes every tool-call score, and needs all three runs again.
- The tool-call score says nothing about whether the call answers the question.
