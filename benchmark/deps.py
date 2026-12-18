"""The Go and Python libraries that the benchmarks use.

go/go.mod names the Go libraries, so `go build` runs in go/ to read it. The Python
benchmarks import the modules of PYTHON_MODULES; `uv sync --extra bench` puts them in .venv.
"""
import subprocess
import sys
from pathlib import Path

GO_DIR = Path(__file__).resolve().parent / "go"
PYTHON_MODULES = ("msgpack", "tomli_w")


def go_build(src, exe):
    return subprocess.run(["go", "build", "-o", str(exe), str(src)], cwd=GO_DIR, capture_output=True, text=True)


def check_python(python):
    r = subprocess.run([python, "-c", "import " + ", ".join(PYTHON_MODULES)], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"{python} cannot import {', '.join(PYTHON_MODULES)}: run `uv sync --extra bench`, "
                 f"then `uv run python benchmark/...`, or give --python")
