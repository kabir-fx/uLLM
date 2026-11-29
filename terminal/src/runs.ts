/** Where and from what a real recording was made, from its bench session's `env.json`. */
export interface Recording {
  /** The recording's path in the repo; the bundled trace is a copy of it. */
  from: string;
  chip: string;
  memoryGb: number;
  commit: string;
  /** The working tree had uncommitted changes when it was recorded. */
  dirty: boolean;
}

export interface Run {
  id: string;
  title: string;
  /** The trace's path under the build's base. */
  trace: string;
  /** Null for synthetic fixtures; their hello labels them simulated (decision 0003). */
  recording: Recording | null;
}

/** The runs the replay picker offers; the first is the default (decision 0026). */
export const RUNS: readonly Run[] = [
  {
    id: "m3-kv-grid-b",
    title: "workload B, shared prefix · concurrency 8 · Qwen3-0.6B bf16",
    trace: "runs/m3-kv-grid-b.jsonl.gz",
    recording: {
      from: "bench/results/m3/kv-grid-b/ullm.jsonl.gz",
      chip: "Apple M4",
      memoryGb: 16,
      commit: "8f2b083497f6d16c5164a1de7e114626fed1a657",
      dirty: false,
    },
  },
  {
    id: "m3-kv-grid-c",
    title: "workload C, one 8k prompt · concurrency 8 · Qwen3-0.6B bf16",
    trace: "runs/m3-kv-grid-c.jsonl.gz",
    recording: {
      from: "bench/results/m3/kv-grid-c/ullm.jsonl.gz",
      chip: "Apple M4",
      memoryGb: 16,
      commit: "8f2b083497f6d16c5164a1de7e114626fed1a657",
      dirty: false,
    },
  },
  {
    id: "m2-telemetry-c8",
    title: "workload A, chat · concurrency 8 · Qwen3-0.6B bf16",
    trace: "runs/m2-telemetry-c8.jsonl.gz",
    recording: {
      from: "bench/results/m2/telemetry/ullm-on.jsonl.gz",
      chip: "Apple M4",
      memoryGb: 16,
      commit: "fab197c68f596460cb5383e8c4dccc66a0bb8c6d",
      dirty: true,
    },
  },
  { id: "steady-chat", title: "steady chat (synthetic)", trace: "telemetry/steady-chat.jsonl.gz", recording: null },
  {
    id: "prefix-pressure",
    title: "prefix pressure (synthetic)",
    trace: "telemetry/prefix-pressure.jsonl.gz",
    recording: null,
  },
];
