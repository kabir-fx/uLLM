# JSONSchemaBench, Glaiveai2K and Github_medium, 100 test schemas each

The structured-output schema set of Q6 (decision 0048).

- **Source:** JSONSchemaBench, Geng et al., "Generating Structured Outputs from Language Models: Benchmark and Studies", <https://arxiv.org/abs/2501.10868>; the dataset `epfl-dlab/JSONSchemaBench` on Hugging Face at revision `5bd0f4640badc6f3f02df796421d21cb0ca0b141`.
- **Files read:** `Glaiveai2K/test-00000-of-00001.parquet` (513 rows, sha256 `d41787c61640185e34f7c6dc6026313d0e5ac3cdd43c77522688d583c12916a2`) and `Github_medium/test-00000-of-00001.parquet` (586 rows, sha256 `75faffa85c98edf2db596e3e1d2b5bf580b864389f578599c38c6512daf9854d`).
- **This copy:** the first 100 rows of each, in file order, as JSON Lines: `Glaiveai2K-test-100.jsonl` (sha256 `2c5be81f0169318cc6dad53e4cac3a97f850e4151fe119947f9a41b10c2d6a64`) and `Github_medium-test-100.jsonl` (sha256 `56701d0cf87e06354ae1ffea5e46431cd5379310b8b4b5a278a49a3a9dbccc0a`). Each line is `{"unique_id", "json_schema"}`, both strings as the parquet holds them.
- **Prompt:** the benchmark's own system message, `"You need to generate a JSON object that matches the schema below."`, then the schema as the user message, from `core/messages.py` of <https://github.com/epfl-dlab/jsonschemabench> at commit `8003e8405c4d8d8b327b1eb472c9856297d75493`. That code adds two worked examples by default; this eval uses none, so the prompt is the same for every schema.
- **License:** MIT, as the dataset card states ("This dataset is provided under the MIT License"). The repository has no license file to copy.

Made with:

```sh
rev=5bd0f4640badc6f3f02df796421d21cb0ca0b141
uv run python -c "from huggingface_hub import hf_hub_download as get
for s in ('Glaiveai2K', 'Github_medium'):
    get('epfl-dlab/JSONSchemaBench', f'{s}/test-00000-of-00001.parquet', repo_type='dataset', revision='$rev', local_dir='raw')"
uv run --no-project --with pyarrow==21.0.0 python -c "import json, pyarrow.parquet as pq
for s in ('Glaiveai2K', 'Github_medium'):
    rows = pq.read_table(f'raw/{s}/test-00000-of-00001.parquet').to_pylist()[:100]
    with open(f'{s}-test-100.jsonl', 'w') as f:
        f.writelines(json.dumps({'unique_id': r['unique_id'], 'json_schema': r['json_schema']}) + '\n' for r in rows)"
```

`evals/data.py` refuses a copy whose sha256 is not the one it records.
