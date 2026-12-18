#!/usr/bin/env python3
"""Evaluate tagging and retrieval against the gold set (evaluation stage).

    python scripts/evaluate.py gold select               # draw the held-out gold items
    python scripts/evaluate.py gold annotate             # two-pass annotation and adjudication
    python scripts/evaluate.py tagging --runs 3          # Micro-F1 / Macro-F1: DAG-guided, flat, supervised
    python scripts/evaluate.py retrieval --runs 3        # P@k, NDCG@k, MAP and latency on judged queries
    python scripts/evaluate.py billing                   # exact cost from recorded API usage

Reads and writes runs/{run}/evaluation/ and paper/tables/ (TAXONOMY_RUN, default v2). `<task> --help`
lists a task's flags; `billing` takes none and runs at once.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

_TASKS = {
    "gold": "taxonomy.evaluation.gold",
    "tagging": "taxonomy.evaluation.tagging_eval",
    "retrieval": "taxonomy.evaluation.retrieval_eval",
    "billing": "taxonomy.evaluation.billing",
}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in _TASKS:
        sys.exit(f"usage: evaluate.py {{{'|'.join(_TASKS)}}} [args...]")
    task = sys.argv.pop(1)  # strip the subcommand so the target sees its own args
    import importlib

    importlib.import_module(_TASKS[task]).main()


if __name__ == "__main__":
    main()
