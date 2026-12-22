#!/usr/bin/env python3
"""Establish the taxonomy DAG from the corpus (Part 1).

    python scripts/establish.py types                    # Task A: the types (nodes), root types included, cited
    python scripts/establish.py edges [--dry-run]        # Task B: the is-a edges between types, by token likelihood
    python scripts/establish.py tree                     # the whole tree of Tasks A and B as a page (taxonomy_tree.html)
    python scripts/establish.py dag                      # the DAG of Tasks A and B as an interactive plot (taxonomy_dag.html)
    python scripts/establish.py term_types               # earlier form of Task A: facet records with their types
    python scripts/establish.py is_a [--dry-run]         # earlier form of Task B: one is-a distribution per facet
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
    "types": "taxonomy.establishment.type_nodes",
    "edges": "taxonomy.establishment.type_edges",
    "tree": "taxonomy.establishment.tree_dashboard",
    "dag": "taxonomy.establishment.dag_plot",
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
