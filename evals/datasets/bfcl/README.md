# BFCL v4, simple_python and multiple

The tool-call task set of Q6 (decision 0045).

- **Source:** the Berkeley Function Calling Leaderboard, Patil et al., <https://github.com/ShishirPatil/gorilla/tree/main/berkeley-function-call-leaderboard>.
- **Files:** `berkeley-function-call-leaderboard/bfcl_eval/data/BFCL_v4_simple_python.json` (400 lines, sha256 `82dd63ba502eb2520c6b5d1d9a5c4b590e03ff261565175561f6228a367d1991`) and `BFCL_v4_multiple.json` (200 lines, sha256 `aef168155ebd74b7ac2401198b201343bc7d16d7a3d7e0d4e6d8ee82c6969b2a`) at commit `6ea57973c7a6097fd7c5915698c54c17c5b1b6c8`.
- **This copy:** both files, unchanged. Each line is one item, `{"id", "question", "function"}`: one user turn and the tools it may call. `simple_python` gives one tool, `multiple` two to four. The `possible_answer` files are not copied: Q6 measures validity, not the answer.
- **License:** Apache License 2.0. The full text is in [LICENSE](LICENSE), copied from the repository root at the same commit. The repository has no NOTICE file.

Made with:

```sh
base=https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8
for f in BFCL_v4_simple_python.json BFCL_v4_multiple.json; do
  curl -sSfL -o $f $base/berkeley-function-call-leaderboard/bfcl_eval/data/$f
done
curl -sSfL -o LICENSE $base/LICENSE
```

`evals/data.py` refuses a copy whose sha256 is not the one it records, and converts each tool at load time as BFCL's `convert_to_tool` does for OpenAI endpoints.
