#!/usr/bin/env python3
"""Establish the taxonomy DAG from the corpus (Part 1).

    python scripts/establish.py term_types               # Task A: term types and values, cited
    python scripts/establish.py is_a [--dry-run]         # Task B: is-a distributions -> DAG and metrics
    python scripts/establish.py dashboard                # DAG viewer (is_a_dashboard.html)
    python scripts/establish.py radial                   # radial DAG viewer (is_a_radial.html)
    python scripts/establish.py compare                  # current Task B run against the Haiku baseline
    python scripts/establish.py agreement A.json B.json  # agreement between two Task A runs

Reads and writes runs/{run}/establishment/ (TAXONOMY_RUN, default v2). `<task> --help` lists a task's
flags; `dashboard` takes none and runs at once.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

_TASKS = {
    "term_types": "taxonomy.establishment.term_types",
    "is_a": "taxonomy.establishment.is_a",
    "dashboard": "taxonomy.establishment.dashboard",
    "radial": "taxonomy.establishment.radial_dashboard",
    "compare": "taxonomy.establishment.compare_dashboard",
    "agreement": "taxonomy.establishment.agreement",
}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in _TASKS:
        sys.exit(f"usage: establish.py {{{'|'.join(_TASKS)}}} [args...]")
    task = sys.argv.pop(1)  # strip the subcommand so the target sees its own args
    import importlib

    importlib.import_module(_TASKS[task]).main()


if __name__ == "__main__":
    main()
