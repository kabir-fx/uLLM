# uLLM task runner. `make` lists the targets.
# Targets that a later task implements fail loudly and name that task.

SHELL := /bin/bash
.DEFAULT_GOAL := help

define todo
	@echo "make $@: not implemented yet (arrives in $(1), see docs/AGENT_ROADMAP.md section 7)" >&2; exit 2
endef

.PHONY: help
help: ## List targets
	@grep -E '^[a-z][a-z-]*:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

# --- Fast checks: no model, no GPU, runs anywhere ---------------------------

.PHONY: check check-py check-ts check-go chaos tracing
check: check-py check-ts check-go ## Lint, types, unit and property tests (no model needed)
	@echo "make check: all passed"

UV := uv run --locked

check-py: ## Ruff lint and format check, mypy, unit and property tests
	$(UV) ruff check
	$(UV) ruff format --check
	$(UV) mypy
	$(UV) pytest -m "not mlx" tests/unit tests/property

check-ts: ## Terminal: generated contract types are fresh, typecheck, unit tests, local and hosted builds, browser smoke test
	pnpm -C terminal install --frozen-lockfile --silent
	pnpm -C terminal check:contracts
	pnpm -C terminal typecheck
	pnpm -C terminal test
	pnpm -C terminal build
	pnpm -C terminal build:hosted
	pnpm -C terminal exec playwright install --only-shell chromium
	pnpm -C terminal e2e

TERMINAL_PERF := bench/results/m3/terminal-perf

.PHONY: terminal-perf
terminal-perf: ## M2-T10: the terminal's T7 budgets in Chromium (decision 0027), on the author's Mac on AC power
	pnpm -C terminal install --frozen-lockfile --silent
	pnpm -C terminal build
	pnpm -C terminal build:hosted
	pnpm -C terminal exec playwright install --only-shell chromium
	mkdir -p $(TERMINAL_PERF)
	$(UV) python -m bench.conditions $(TERMINAL_PERF)/env.json
	PERF_OUT=$(abspath $(TERMINAL_PERF)) pnpm -C terminal perf

.PHONY: terminal-hosted
terminal-hosted: ## The hosted replay build in terminal/dist-hosted/ (decision 0026); pages.yml publishes it
	pnpm -C terminal install --frozen-lockfile --silent
	pnpm -C terminal build:hosted

DEMO_VIDEO := terminal/test-results/demo.webm

.PHONY: demo-gif
demo-gif: terminal-hosted ## The README's GIF: 10 s of the hosted replay in Chromium (decision 0030); needs ffmpeg
	pnpm -C terminal build
	pnpm -C terminal exec playwright install --only-shell chromium
	DEMO_OUT=$(abspath $(DEMO_VIDEO)) pnpm -C terminal exec playwright test --project demo
	ffmpeg -y -loglevel error -ss 4 -t 10 -i $(DEMO_VIDEO) \
		-vf "fps=10,scale=1200:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4" \
		docs/assets/demo.gif

check-go: ## Go vet and tests for the router module
	cd router && go vet ./... && go vet -tags chaos ./... && go test ./...

chaos: ## Kill one of three `ullm serve --fake` replicas behind the router mid-run (decision 0045)
	cd router && go test -race -tags chaos -run Chaos -count=1 -v ./cmd/ullm-router/

tracing: ## One connected trace per request through the router and `ullm serve --fake` (decision 0052)
	cd router && go test -race -tags chaos -run '^TestTrace' -count=1 -v ./cmd/ullm-router/

# --- Full check: one target per CI job; ci.yml calls these -------------------

.PHONY: ci ci-core ci-router ci-terminal ci-mlx ci-evals
ci: ci-core ci-router ci-terminal ci-mlx ci-evals ## Full check: every CI job's commands (needs MLX and the model)
	@echo "make ci: all passed"

ci-core: ## CI core job: lint, format, types, every test that needs no model
	$(UV) ruff check
	$(UV) ruff format --check
	$(UV) mypy
	HYPOTHESIS_PROFILE=ci $(UV) pytest -m "not mlx and not router"

ci-router: ## CI router job: gofmt, go vet, tests with the race detector, the chaos and trace tests
	test -z "$$(gofmt -l router)" || { gofmt -l router; exit 1; }
	cd router && go vet ./... && go vet -tags chaos ./... && go test -race ./...
	$(MAKE) chaos
	$(UV) pytest -m router tests/integration
	$(MAKE) tracing

ci-terminal: ## CI terminal job: Chromium's system libraries, then check-ts
	pnpm -C terminal install --frozen-lockfile --silent
	pnpm -C terminal exec playwright install --with-deps --only-shell chromium
	$(MAKE) check-ts

ci-mlx: equivalence ## CI mlx job: equivalence, then the other tests marked mlx; a missing model fails instead of skipping
	ULLM_REQUIRE_MODEL=1 $(UV) pytest -m mlx --ignore=tests/equivalence --durations=10

EVAL_GATE_MODEL ?= qwen3-0.6b-bf16
EVAL_GATE_OUT ?= $(shell mktemp -d)

ci-evals: ## CI evals job: 20 GSM8K items through ullm serve, red below the runner baseline minus 2 (decision 0043)
	$(UV) python scripts/fetch_models.py $(EVAL_GATE_MODEL)
	$(UV) python -m evals.gate --model $(EVAL_GATE_MODEL) --out $(EVAL_GATE_OUT)

.PHONY: contracts
contracts: ## Regenerate the telemetry (C2) and control JSON Schemas and their TypeScript types
	$(UV) python -m scripts.export_contracts
	pnpm -C terminal gen:contracts

.PHONY: fixtures
fixtures: ## Regenerate the synthetic telemetry traces in terminal/fixtures/
	$(UV) python scripts/make_fixtures.py

.PHONY: test
test: ## Every test that runs without the model
	$(UV) pytest -m "not mlx"

# --- Model-backed and system targets -----------------------------------------

EVAL_MODEL ?= qwen3-0.6b-bf16
EVAL_OUT ?= evals/results/m4/$(EVAL_MODEL)

.PHONY: evals
evals: ## Q5 evals for one model (decision 0036): EVAL_MODEL=<key>, EVAL_OUT=<new directory>
	$(UV) python -m evals.run --model $(EVAL_MODEL) --out $(EVAL_OUT)

.PHONY: evals-quant
EVAL_QUANT_DIR := evals/results/m6
evals-quant: ## M6-T2: the evals for bf16, 8-bit and 4-bit into evals/results/m6/t2-*, on AC power from a clean tree (decisions 0040, 0047)
	@for q in bf16 8bit 4bit; do \
		test ! -e $(EVAL_QUANT_DIR)/t2-qwen3-0.6b-$$q || { echo "$(EVAL_QUANT_DIR)/t2-qwen3-0.6b-$$q exists"; exit 2; }; \
	done
	# Outside the tree until all three end: an earlier run's untracked results would mark the next one dirty.
	tmp=$$(mktemp -d) && \
	for q in bf16 8bit 4bit; do \
		$(UV) python -m evals.run --model qwen3-0.6b-$$q --out $$tmp/t2-qwen3-0.6b-$$q || exit 1; \
	done && \
	mkdir -p $(EVAL_QUANT_DIR) && \
	mv $$tmp/t2-qwen3-0.6b-* $(EVAL_QUANT_DIR)/
	$(UV) python -m evals.table

.PHONY: evals-structured
evals-structured: ## M6-T3: structured output for bf16, 8-bit and 4-bit into evals/results/m6/t3-*, and its throughput cost into bench/results/m6/t3-throughput, on AC power from a clean tree (decision 0049)
	@for q in bf16 8bit 4bit; do \
		test ! -e $(EVAL_QUANT_DIR)/t3-qwen3-0.6b-$$q || { echo "$(EVAL_QUANT_DIR)/t3-qwen3-0.6b-$$q exists"; exit 2; }; \
	done
	@test ! -e bench/results/m6/t3-throughput || { echo "bench/results/m6/t3-throughput exists"; exit 2; }
	# Outside the tree until every run ends: an earlier run's untracked results would mark the next one dirty.
	tmp=$$(mktemp -d) && \
	$(UV) python -m evals.structured --throughput --model qwen3-0.6b-bf16 --out $$tmp/t3-throughput || exit 1; \
	for q in bf16 8bit 4bit; do \
		$(UV) python -m evals.structured --model qwen3-0.6b-$$q --out $$tmp/t3-qwen3-0.6b-$$q || exit 1; \
	done && \
	mkdir -p $(EVAL_QUANT_DIR) bench/results/m6 && \
	mv $$tmp/t3-qwen3-0.6b-* $(EVAL_QUANT_DIR)/ && \
	mv $$tmp/t3-throughput bench/results/m6/
	$(UV) python -m evals.table

.PHONY: kv-grid-runs
kv-grid-runs: ## M3-T8: workloads B and C at concurrency 8, recorded into bench/results/m3/kv-grid-* for the replays (decision 0041)
	@for w in b c; do \
		test ! -e bench/results/m3/kv-grid-$$w || { echo "bench/results/m3/kv-grid-$$w exists"; exit 2; }; \
	done
	# Outside the tree until both end: the first run's untracked results would mark the second dirty.
	tmp=$$(mktemp -d) && \
	for w in b c; do \
		$(UV) python -m bench.run --target ullm --workload bench/workloads/$$w.json \
			--concurrency 8 --repeats 1 --warmup 0 --out $$tmp/kv-grid-$$w \
			--launch "uv run --locked ullm serve --record $$tmp/kv-grid-$$w/ullm.jsonl.gz" || exit 1; \
	done && \
	mv $$tmp/kv-grid-* bench/results/m3/

.PHONY: models goldens goldens-check
models: ## Download the default model at its pinned revision (others: scripts/fetch_models.py --list)
	$(UV) python scripts/fetch_models.py

goldens: ## Regenerate the golden token IDs from mlx-lm (after a model, prompt or library change)
	$(UV) python scripts/make_goldens.py

goldens-check: ## Regenerate the goldens in memory and compare them in full
	$(UV) python scripts/make_goldens.py --check

.PHONY: bench-baselines
bench-baselines: models ## M1-T7: the c1 and c8 sessions of decision 0016, on an idle Mac on AC power
	$(UV) python -m bench.session bench/groups/m1-c1.json --settle 240 --out bench/results/m1/c1
	$(UV) python -m bench.session bench/groups/m1-c8.json --settle 600 --out bench/results/m1/c8
	$(UV) python -m bench.analysis bench/results/m1/c1 bench/results/m1/c8 --compare \
		> bench/results/m1/comparison.md

.PHONY: bench-telemetry
bench-telemetry: models ## M2-T4: telemetry on against off at c8 (decision 0023), on an idle Mac on AC power
	$(UV) python -m bench.session bench/groups/m2-telemetry.json --settle 600 --out bench/results/m2/telemetry

SWEEP := bench/results/m2/sweep
SWEEP_SESSIONS := $(SWEEP)/c1 $(SWEEP)/c2 $(SWEEP)/c4 $(SWEEP)/c8 $(SWEEP)/c16

.PHONY: bench-sweep
bench-sweep: models ## M2-T6: the c1 to c16 sessions of decision 0028, on an idle Mac on AC power
	$(UV) python -m bench.session bench/groups/m2-c1.json --settle 240 --out $(SWEEP)/c1
	$(UV) python -m bench.session bench/groups/m2-c2.json --settle 600 --out $(SWEEP)/c2
	$(UV) python -m bench.session bench/groups/m2-c4.json --settle 600 --out $(SWEEP)/c4
	$(UV) python -m bench.session bench/groups/m2-c8.json --settle 600 --out $(SWEEP)/c8
	# A 16 GB Mac may swap at c16 (claims row 33): the verdict is recorded, the sweep goes on.
	-$(UV) python -m bench.session bench/groups/m2-c16.json --settle 600 --out $(SWEEP)/c16
	# Expected to fail: it records whether cached mlx-lm fits at c16 on an idle Mac.
	-$(UV) python -m bench.session bench/groups/m2-c16-cache.json --settle 0 --blocks 1 \
		--out $(SWEEP)/c16-cache
	$(UV) python -m scripts.step_costs --out $(SWEEP)
	$(UV) python -m bench.steps $(SWEEP_SESSIONS)
	$(UV) python -m bench.analysis $(SWEEP_SESSIONS) --sweep > $(SWEEP)/comparison.md
	$(MAKE) readme

M3 := bench/results/m3
M3_RUNS := b-c4 b-c8 c-c8 b-c8-mlx-cache c-c8-mlx gather-tax

.PHONY: bench-m3
bench-m3: models ## M3-T9: workload B with the cache on and off, workload C's stall, KV memory, the gather tax (decision 0042), on an idle Mac on AC power from a clean tree
	@for r in $(M3_RUNS); do \
		test ! -e $(M3)/$$r || { echo "$(M3)/$$r exists"; exit 2; }; \
	done
	# Outside the tree until every run ends: one run's untracked results would mark the next dirty.
	# A judged session writes summary.md; a DISCARDED one is kept, like M2's c16 (decision 0028).
	tmp=$$(mktemp -d) && \
	{ $(UV) python -m bench.session bench/groups/m3-b-c4.json --workload bench/workloads/b-session.json \
		--settle 600 --out $$tmp/b-c4; test -e $$tmp/b-c4/summary.md; } && \
	{ $(UV) python -m bench.session bench/groups/m3-b-c8.json --workload bench/workloads/b-session.json \
		--settle 600 --out $$tmp/b-c8; test -e $$tmp/b-c8/summary.md; } && \
	{ $(UV) python -m bench.session bench/groups/m3-c-c8.json --workload bench/workloads/c.json \
		--settle 600 --out $$tmp/c-c8; test -e $$tmp/c-c8/summary.md; } && \
	{ $(UV) python -m bench.session bench/groups/m3-b-c8-mlx-cache.json \
		--workload bench/workloads/b-session.json --settle 0 --blocks 1 --out $$tmp/b-c8-mlx-cache; \
	  $(UV) python -m bench.session bench/groups/m3-c-c8-mlx.json --workload bench/workloads/c.json \
		--settle 0 --out $$tmp/c-c8-mlx; \
	  echo "the two mlx-lm attempts may fail on a 16 GB Mac (decision 0042)"; } && \
	$(UV) python -m scripts.kv_layouts --out $$tmp/gather-tax --rows 4 8 --contexts 1024 2048 3328 \
		--prefixes 3072 && \
	$(UV) python -m bench.stall $$tmp/c-c8 && \
	{ test ! -e $$tmp/c-c8-mlx || $(UV) python -m bench.stall $$tmp/c-c8-mlx; } && \
	$(UV) python -m bench.memory $$tmp/b-c4 $$tmp/b-c8 $$tmp/c-c8 && \
	mv $$tmp/* $(M3)/

M3_REST := b-c8-mlx-cache c-c8-mlx gather-tax

.PHONY: bench-m3-rest
bench-m3-rest: models ## M3-T9 after the committed B and C sessions: the mlx-lm attempts, the gather tax (decision 0042)
	@for r in $(M3_REST); do \
		test ! -e $(M3)/$$r || { echo "$(M3)/$$r exists"; exit 2; }; \
	done
	tmp=$$(mktemp -d) && \
	{ $(UV) python -m bench.session bench/groups/m3-b-c8-mlx-cache.json \
		--workload bench/workloads/b-session.json --settle 0 --blocks 1 --out $$tmp/b-c8-mlx-cache; \
	  $(UV) python -m bench.session bench/groups/m3-c-c8-mlx.json --workload bench/workloads/c.json \
		--settle 0 --out $$tmp/c-c8-mlx; \
	  echo "the two mlx-lm attempts may fail on a 16 GB Mac (decision 0042)"; } && \
	$(UV) python -m scripts.kv_layouts --out $$tmp/gather-tax --rows 4 8 --contexts 1024 2048 3328 \
		--prefixes 3072 && \
	{ test ! -e $$tmp/c-c8-mlx || $(UV) python -m bench.stall $$tmp/c-c8-mlx; } && \
	mv $$tmp/* $(M3)/

.PHONY: bench-d
bench-d: models ## M6-T4: replay workload D with the prefix cache on and off into bench/results/m6/d, then turns.md (decision 0051), on an idle Mac on AC power from a clean tree
	test ! -e bench/results/m6/d || { echo "bench/results/m6/d exists"; exit 2; }
	# Outside the tree until it ends, so its untracked results do not mark the tree dirty.
	tmp=$$(mktemp -d) && \
	$(UV) python -m bench.session bench/groups/m6-d.json --workload bench/workloads/d.json \
		--settle 600 --out $$tmp/d && \
	$(UV) python -m bench.turns $$tmp/d && \
	mv $$tmp/d bench/results/m6/d

M7 := bench/results/m7
M7_RUN ?= $(HOME)/ullm-m7-run

.PHONY: bench-m7
bench-m7: ## M7-T1: the matrix sessions named in S (decision 0055), into M7_RUN, on an idle Mac on AC power from a clean tree, after scripts/baselines.sh. Example: make bench-m7 S="a-c8 d"
	test -n "$(S)" || { echo 'name the sessions: make bench-m7 S="a-c8 d"'; $(UV) python -m bench.m7 run -h; exit 2; }
	$(UV) python scripts/fetch_models.py qwen3-1.7b-4bit
	# Outside the tree, so one session's results do not mark the next one's tree dirty.
	$(UV) python -m bench.m7 run --dir $(M7_RUN) $(S)

.PHONY: bench-m7-report
bench-m7-report: ## M7-T1: once every session in M7_RUN has run, the reports, then a copy into bench/results/m7 (decision 0055)
	test ! -e $(M7) || { echo "$(M7) exists"; exit 2; }
	$(UV) python -m bench.m7 complete --dir $(M7_RUN)
	$(UV) python -m bench.steps $(M7_RUN)/a-c1 $(M7_RUN)/a-c2 $(M7_RUN)/a-c4 $(M7_RUN)/a-c8 $(M7_RUN)/a-c16 \
		$(M7_RUN)/a-r1 $(M7_RUN)/a-r2 $(M7_RUN)/a-r3 $(M7_RUN)/a-r4 $(M7_RUN)/a-r5
	$(UV) python -m bench.analysis $(M7_RUN)/a-c1 $(M7_RUN)/a-c2 $(M7_RUN)/a-c4 $(M7_RUN)/a-c8 --sweep \
		> $(M7_RUN)/closed.md
	$(UV) python -m bench.analysis $(M7_RUN)/a-r1 $(M7_RUN)/a-r2 $(M7_RUN)/a-r3 $(M7_RUN)/a-r4 \
		$(M7_RUN)/a-r5 --sweep > $(M7_RUN)/open.md
	$(UV) python -m bench.stall $(M7_RUN)/c-c8
	$(UV) python -m bench.memory $(M7_RUN)/b-c8 $(M7_RUN)/c-c8
	$(UV) python -m bench.turns $(M7_RUN)/d
	mkdir -p $(M7) && cp -R $(M7_RUN)/ $(M7)/

M5 := bench/results/m5

.PHONY: bench-routing
bench-routing: models ## M5-T6: round-robin against prefix-aware routing over two replicas, on workload B and its 8-prompt variant, then routing.md (decision 0054), on an idle Mac on AC power from a clean tree
	@for r in b b-multi; do \
		test ! -e $(M5)/$$r || { echo "$(M5)/$$r exists"; exit 2; }; \
	done
	# Outside the tree until both end, so the first session's results do not mark the tree dirty.
	# A judged session writes summary.md; a DISCARDED one is kept, as in bench-m3.
	tmp=$$(mktemp -d) && \
	{ $(UV) python -m bench.session bench/groups/m5-b.json --workload bench/workloads/b-session.json \
		--settle 600 --out $$tmp/b; test -e $$tmp/b/summary.md; } && \
	{ $(UV) python -m bench.session bench/groups/m5-b-multi.json \
		--workload bench/workloads/b-multi.json --settle 600 --out $$tmp/b-multi; \
	  test -e $$tmp/b-multi/summary.md; } && \
	$(UV) python -m bench.routing $$tmp/b $$tmp/b-multi && \
	mkdir -p $(M5) && mv $$tmp/b $$tmp/b-multi $(M5)/

.PHONY: readme
readme: ## Regenerate the README's benchmark and quantization tables from committed results (decisions 0030, 0040)
	$(UV) python -m bench.readme
	$(UV) python -m evals.table

COMPOSE := docker compose -f deploy/docker-compose.yml

.PHONY: grafana grafana-down
grafana: ## Prometheus, Grafana and Jaeger in Docker for `ullm serve` on :8000, or `ullm-router` on :8000 and replicas on :8001-8003; open http://127.0.0.1:3000/ and http://127.0.0.1:16686/
	$(COMPOSE) up -d

grafana-down: ## Stop the Prometheus, Grafana and Jaeger containers
	$(COMPOSE) down

.PHONY: test-mlx equivalence bench-smoke sim up verify
test-mlx: ## Tests marked mlx: need MLX (Apple Silicon); the model from M0-T7 on
	$(UV) pytest -m mlx

equivalence: models ## Token-for-token equivalence against mlx-lm (needs the model); a missing model fails
	ULLM_REQUIRE_MODEL=1 $(UV) pytest -m mlx tests/equivalence

bench-smoke: models ## Short benchmark run, for before/after numbers in a pull request (not a B5 run)
	$(UV) python -m bench.run --target ullm --launch "$(UV) ullm serve" \
		--requests 16 --warmup 2 --repeats 1 --cooldown 0

sim: ## Run the real engine on FakeRunner with fake clients, then check the trace (no model)
	$(UV) ullm sim

UP_SERVE ?= --fake
up: ## Three replicas (UP_SERVE, default --fake), the router, the launcher and the terminal; prints the URL (decision 0050)
	UP_SERVE="$(UP_SERVE)" scripts/up.sh

verify: ## Reproduce the claims marked verify in docs/CLAIMS.md on any Apple Silicon Mac (decision 0030)
	@[ "$$(uname -sm)" = "Darwin arm64" ] || { echo "make verify: needs an Apple Silicon Mac" >&2; exit 2; }
	$(MAKE) models
	ULLM_REQUIRE_MODEL=1 ULLM_GOLDEN_TOKENS=128 $(UV) pytest -m mlx tests/equivalence
	HYPOTHESIS_PROFILE=ci $(UV) pytest tests/property
	$(UV) ullm sim
	$(MAKE) bench-smoke
	@echo "make verify: all passed"
