# 0045: Tool-call validity on BFCL through `ullm serve`, in the quantization table

**Status:** accepted · **Task:** M6-T2 (Q6, Q5)

## Context

Q6 asks for the share of tool calls that parse and match the declared schema. Q5 puts tool-call validity beside perplexity and exact match for bf16, 8-bit and 4-bit. Decision 0036 left `EvalResult.tool_calls` as `None` for this task. Decision 0040 said this task adds a tool-call row with new runs of all three, and its table refuses runs from two commits. Decision 0044's server parses `<tool_call>` blocks: a call becomes `tool_calls` only with a declared name and every required argument, and a block that fails reaches the client as content. The server does not check types, enums or nesting.

## Decision

1. **Dataset** (the author's choice): BFCL v4 `simple_python` (400 items, one tool each) and `multiple` (200 items, two to four tools), byte for byte at gorilla commit `6ea5797`, Apache 2.0, in `evals/datasets/bfcl/`. `evals.data.bfcl` checks their sha256 like the other datasets. Each item sends its one user turn. The `possible_answer` files are not copied: Q6 measures validity, not the answer.
2. **Conversion:** `evals.data.openai_tool` ports BFCL's `convert_to_tool` for `ModelStyle.OPENAI_COMPLETIONS` at that commit, read from `bfcl_eval/model_handler/utils.py` and `bfcl_eval/constants/type_mappings.py`. A dot in a name becomes `_` (the server's name pattern refuses dots), BFCL's types become JSON Schema types through `GORILLA_TO_OPENAPI`, a `float` gets `format: float` and " This is a float type value." in its description, and nested types convert only to the depths BFCL converts them. No item has a `response` field. BFCL's `load_dataset_entry` (`bfcl_eval/utils.py`) also appends " Note that the provided function is in Python 3 syntax." to each description by default, before `convert_to_tool`. The eval leaves that hint out (the author's choice): Q6 measures schema validity, not a score to compare with the BFCL leaderboard, so the prompts are the tools as BFCL converts them and nothing more. A test holds every converted schema valid under Draft 2020-12 and every name valid for the server.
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
8. **The footprint keeps the server's default prefix cache** (the author's choice). Since decision 0037 the cache is on by default, and it keeps each prompt's full blocks as Cached after the reply. So the GSM8K run's peak footprint grows with the prompts asked, and the table's memory row includes it. The table note says so. Scores do not depend on it.

## Alternatives considered

- **BFCL `simple_python` alone, first 200 items.** It matches the GSM8K size but drops the tool choice of `multiple`, and its standard error is near 3.5 points against near 2 at 600. Lost on 1.
- **A hand-written set.** It needs no conversion, but nobody else measured it, and writing it risks tuning to the model. Lost on 1.
- **Score argument correctness from `possible_answer`.** Q6 asks for validity. It is a larger scorer for a question the spec does not ask.
- **A separate tool-call table with its own runs.** Faster, but the quantization results then live in two tables at two commits. Lost on 7.
- **One server for both parts.** It saves one model load, but the footprint would mix both parts. Lost on 6.
- **`--prefix-cache off` for the evals**, as the M1 and M2 bench groups pin it. The memory row would then compare the weights, as M4-T2's did, but it needs a fourth run. Lost on 8.

## Consequences

- The committed runs (claim 61) ran at `81379bf` on AC power, from 16:47 to 17:41 UTC on 2026-11-30. Tool calls are valid in 564, 566 and 430 of 600 replies for bf16, 8-bit and 4-bit. 4-bit's loss is mostly replies with no call: 164, against 31 and 29.
- Each model's perplexity and its 200 GSM8K replies equal the M4-T2 runs' byte for byte. The engine changes between `793bd60` and `81379bf` (prefix cache, preemption, cache salt) changed none of those 600 replies.
- bf16 gives 61.0 output tok/s against M4-T2's 68.5, while 8-bit and 4-bit are at or above theirs (108.0 against 103.1, 150.7 against 137.7). The runs charged the battery from 20% to 44%, and M4-T2's ran at 80% without charging. The cause of bf16's drop is not measured.
- Server peak footprints are 3.51, 2.99 and 2.78 GiB, against M4-T2's 1.77, 1.26 and 0.99. The gap is 1.73 to 1.79 GiB for each model: the KV a cached block holds has the same size whatever the weights are.

- A change to the dataset, the conversion, the cap, the outcome rules or `jsonschema` changes every tool-call score, and needs all three runs again.
- The tool-call score says nothing about whether the call answers the question.
