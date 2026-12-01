"""The README's quantization and structured-output tables are the ones `evals.table` makes from
the committed runs (Q5 and Q6, rule 8, decisions 0040 and 0049)."""

from pathlib import Path

from bench.readme import splice
from evals.table import (
    BEGIN,
    END,
    RUNS,
    STRUCTURED_BEGIN,
    STRUCTURED_END,
    STRUCTURED_RUNS,
    THROUGHPUT_RUN,
    load,
    load_structured,
    load_throughput,
    structured_table,
    table,
)

ROOT = Path(__file__).resolve().parents[2]


def test_the_readme_quantization_table_is_generated_from_the_committed_runs() -> None:
    readme = (ROOT / "README.md").read_text()
    fresh = table([load(ROOT / p) for p in RUNS])
    assert splice(readme, fresh, BEGIN, END) == readme, "README.md is stale: run `make readme`"


def test_the_readme_structured_output_table_is_generated_from_the_committed_runs() -> None:
    readme = (ROOT / "README.md").read_text()
    fresh = structured_table(
        [load_structured(ROOT / p) for p in STRUCTURED_RUNS], load_throughput(ROOT / THROUGHPUT_RUN)
    )
    assert splice(readme, fresh, STRUCTURED_BEGIN, STRUCTURED_END) == readme, (
        "README.md is stale: run `make readme`"
    )
