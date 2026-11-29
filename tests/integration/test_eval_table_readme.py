"""The README's quantization table is the one `evals.table` makes from the committed M4-T2
runs (Q5, rule 8, decision 0037)."""

from pathlib import Path

from bench.readme import splice
from evals.table import BEGIN, END, RUNS, load, table

ROOT = Path(__file__).resolve().parents[2]


def test_the_readme_quantization_table_is_generated_from_the_committed_runs() -> None:
    readme = (ROOT / "README.md").read_text()
    fresh = table([load(ROOT / p) for p in RUNS])
    assert splice(readme, fresh, BEGIN, END) == readme, "README.md is stale: run `make readme`"
