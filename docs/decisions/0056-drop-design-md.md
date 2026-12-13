# 0056: No DESIGN.md; the quiz and teach-back notes carry P6

**Status:** accepted · **Task:** M2-T13, M7-T5

## Context

P6 asked the author to write `docs/DESIGN.md` in their own words, one section per milestone, as the guard against risk R-8 (the author cannot defend agent-written code). Gate A (M2-T13) and Gate B (M7-T5) waited on it. The file held the skeleton and part of M0.

The author worked through the design another way: each mechanism as a short story (problem, measurement, choice, cost), answering questions on each one. The decision records, the claims ledger and the `bench/results` gap reports already hold the written design.

## Decision

The author's call: there is no `docs/DESIGN.md`.

- P6 is `docs/AI_LOG.md`, the gate quiz and the resume lines.
- M2-T13 is the quiz for M1 and M2 and the resume lines. M7-T5 is the final quiz and the resume.
- R-8's guard is teach-back notes, the quiz at every gate and the catch log.
- `/quiz` names the topics to revisit, not sections to write.
- P3, the published write-up, is M7-T2 and is not affected.

## Alternatives considered

- **Keep DESIGN.md, short.** A few paragraphs per milestone, written from the stories. Lost: the author judged it a repeat of work already done.
- **Agents write DESIGN.md.** Lost: R-8 is about the author's understanding; an agent-written file proves nothing about it.

## Consequences

- Gates A and B no longer wait on a document. They still need the quiz.
- R-8 rests on the quiz, the teach-back notes and the catch log. A gate quiz with topics marked **missing** is the signal to revisit.
- Decision 0031 and the planning documents in `docs/` still name `DESIGN.md`. They are records of what was planned and are not rewritten.
