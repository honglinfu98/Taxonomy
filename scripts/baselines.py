#!/usr/bin/env python3
"""Catalogue baselines (RQ5) and Task A ablations (RQ6).

    python scripts/baselines.py zeroshot | rag | tnt     # alternative catalogues from the same corpus
    python scripts/baselines.py expert_key               # dimensions of the two taxonomy papers
    python scripts/baselines.py structure                # Task B on a baseline catalogue
    python scripts/baselines.py downstream               # tag the gold items with each catalogue
    python scripts/baselines.py judge                    # LLM-judged agreement between catalogues
    python scripts/baselines.py compare                  # RQ5 table
    python scripts/baselines.py ablate                   # one Task A run per ingredient removed
    python scripts/baselines.py rq6                      # RQ6 table

Reads and writes runs/{run}/baselines/ and runs/{run}/ablations/ (TAXONOMY_RUN, default v2). `<task> --help`
lists a task's flags; see taxonomy/baselines/README.md.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

_TASKS = {
    "zeroshot": "taxonomy.baselines.zeroshot",
    "rag": "taxonomy.baselines.rag",
    "tnt": "taxonomy.baselines.tnt",
    "expert_key": "taxonomy.baselines.expert_key",
    "structure": "taxonomy.baselines.structure",
    "downstream": "taxonomy.baselines.downstream",
    "judge": "taxonomy.baselines.judge",
    "compare": "taxonomy.baselines.compare",
    "ablate": "taxonomy.baselines.ablate",
    "rq6": "taxonomy.baselines.rq6",
}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in _TASKS:
        sys.exit(f"usage: baselines.py {{{'|'.join(_TASKS)}}} [args...]")
    task = sys.argv.pop(1)  # strip the subcommand so the target sees its own args
    import importlib

    importlib.import_module(_TASKS[task]).main()


if __name__ == "__main__":
    main()
