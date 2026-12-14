"""``scripts/baselines.sh`` refuses an Ollama other than the pinned one (decision 0055 item 11),
with stub ``uv`` and ``ollama`` on PATH so nothing is installed or pulled."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

PINNED = "0.40.17"

SERVE = """
import http.server, json, os
host, port = os.environ["OLLAMA_HOST"].split(":")
class Version(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        version = os.environ["STUB_SERVER_VERSION"]
        body = json.dumps({"version": version}, separators=(",", ":")).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
http.server.HTTPServer((host, int(port)), Version).serve_forever()
"""


def _stubs(bin_dir: Path, cli_says: str) -> None:
    bin_dir.mkdir()
    (bin_dir / "serve.py").write_text(SERVE)
    ollama = f"""#!/bin/sh
case "$1" in
  --version) printf '%s\\n' '{cli_says}' ;;
  serve) exec {sys.executable} {bin_dir / "serve.py"} ;;
  *) exit 0 ;;
esac
"""
    for name, text in {"uv": "#!/bin/sh\nexit 0\n", "ollama": ollama}.items():
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)


def _run(tmp_path: Path, server_version: str, cli_says: str) -> subprocess.CompletedProcess[str]:
    _stubs(tmp_path / "bin", cli_says)
    env = {
        **os.environ,
        "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "STUB_SERVER_VERSION": server_version,
    }
    return subprocess.run(
        ["scripts/baselines.sh"], env=env, capture_output=True, text=True, timeout=60
    )


@pytest.mark.parametrize(
    ("server_version", "cli_says"),
    [
        ("0.41.0", f"ollama version is {PINNED}"),
        ("0.41.0", f"ollama version is {PINNED}\nWarning: client version is 0.41.0"),
    ],
)
def test_an_ollama_serve_of_another_version_is_refused(
    tmp_path: Path, server_version: str, cli_says: str
) -> None:
    done = _run(tmp_path, server_version, cli_says)
    assert done.returncode == 2
    assert f"decision 0055 pins Ollama {PINNED}" in done.stderr
    assert server_version in done.stderr


def test_the_pinned_ollama_serve_passes_the_version_check(tmp_path: Path) -> None:
    done = _run(tmp_path, PINNED, f"ollama version is {PINNED}")
    assert "pins Ollama" not in done.stderr
    assert "is not the weights decision 0055 measured" in done.stderr
