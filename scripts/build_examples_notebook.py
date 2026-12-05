"""Build ``notebooks/ornekler.ipynb`` (every ready-made example) and ``notebooks/bos.ipynb``.

    python scripts/build_examples_notebook.py          # write both notebooks (without outputs)
    python scripts/build_examples_notebook.py --run    # also run the examples and save the outputs

The code cells come from ``strategies.colab``, i.e. from the function behind the "Python code" box of the
site. ``--run`` needs ``pip install nbclient ipykernel matplotlib`` (not part of requirements.txt) and
stops with a message when a cell fails; it never skips one silently.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "stepsizestrategies.settings")

import django  # noqa: E402

django.setup()

from strategies import colab  # noqa: E402

NOTEBOOKS = ROOT / "notebooks"


def write(notebook: dict, name: str) -> Path:
    path = NOTEBOOKS / name
    path.write_text(json.dumps(notebook, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def run(path: Path) -> list[str]:
    """Execute the notebook in place; returns the ids of the cells that failed."""
    import nbformat
    from nbclient import NotebookClient

    nb = nbformat.read(path, as_version=4)
    client = NotebookClient(nb, timeout=900, kernel_name="python3", allow_errors=True,
                            resources={"metadata": {"path": str(path.parent)}})
    for cell in nb.cells:  # pip may be missing in a local venv; Colab installs the package in the first cell
        if cell.cell_type == "code" and cell.source.startswith("!pip"):
            cell["metadata"]["skip_when_running"] = True
    saved_install = [c for c in nb.cells if c.get("metadata", {}).get("skip_when_running")]
    for cell in saved_install:
        cell.source = "# " + cell.source
    client.execute()
    for cell in saved_install:
        cell.source = cell.source[2:]
        cell["metadata"].pop("skip_when_running")
        cell.outputs, cell.execution_count = [], None
    failed = [c["metadata"].get("id", c.get("id")) for c in nb.cells
              if c.cell_type == "code" and any(o.output_type == "error" for o in c.outputs)]
    nbformat.write(nb, path)
    return failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", action="store_true", help="run the examples and save their outputs")
    args = parser.parse_args()

    NOTEBOOKS.mkdir(exist_ok=True)
    examples = write(colab.examples_notebook(), colab.EXAMPLES_FILE)
    write(colab.blank_notebook(), colab.BLANK_FILE)
    print(f"written: {examples.name}, {colab.BLANK_FILE}")
    if args.run:
        failed = run(examples)
        if failed:
            print("FAILED cells:", ", ".join(failed))
            return 1
        print("all cells ran without errors; outputs saved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
