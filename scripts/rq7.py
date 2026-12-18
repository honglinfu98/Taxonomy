#!/usr/bin/env python3
"""Web-sourced token descriptions classified into CoinGecko categories (RQ7).

    python scripts/rq7.py collect                        # CoinGecko descriptions and categories
    python scripts/rq7.py labels                         # items and the category label set
    python scripts/rq7.py classify                       # LLM classifiers with and without the catalogue
    python scripts/rq7.py supervised                     # TF-IDF and tag-indicator logistic regression
    python scripts/rq7.py report                         # RQ7 table and failure cases

Reads and writes runs/{run}/rq7/ (TAXONOMY_RUN, default v2). `<task> --help` lists a task's
flags; `report` takes none and runs at once. See taxonomy/rq7/README.md.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

_TASKS = {
    "collect": "taxonomy.rq7.collect",
    "labels": "taxonomy.rq7.labels",
    "classify": "taxonomy.rq7.classify",
    "supervised": "taxonomy.rq7.supervised",
    "report": "taxonomy.rq7.report",
}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in _TASKS:
        sys.exit(f"usage: rq7.py {{{'|'.join(_TASKS)}}} [args...]")
    task = sys.argv.pop(1)  # strip the subcommand so the target sees its own args
    import importlib

    importlib.import_module(_TASKS[task]).main()


if __name__ == "__main__":
    main()
