#!/usr/bin/env python3
"""Tag content onto the DAG and maintain it (Part 2).

    python scripts/classify.py fetch                     # download the DLT-Corpus shards from Hugging Face
    python scripts/classify.py embed                     # one unit vector per item (needs requirements-gpu.txt)
    python scripts/classify.py fetch --only tweet        # the 14 DLT-Tweets shards (not read by the pipeline)
    python scripts/classify.py embed --only tweet        # one unit vector per tweet, one file per shard
    python scripts/classify.py sample --iter K           # draw a batch of DLT-Corpus items
    python scripts/classify.py tag --iter K              # Task C (v1): tag the batch with the latest catalogue
    python scripts/classify.py task_c_items              # enumerate papers, patents and tweets for Task C (v2)
    python scripts/classify.py task_c [--dry-run]        # Task C (v2): classify items by descending the type tree
    python scripts/classify.py task_d --run TAG --eps E # Task D: residual clusters and branch-guided discovery
    python scripts/classify.py maintain --iter K         # legacy v1 maintenance
    python scripts/classify.py evolve --iter K           # accepted candidates -> next catalogue version
    python scripts/classify.py track                     # evolution_track.{json,md} over all versions
    python scripts/classify.py dag_dashboard             # catalogue DAG as an HTML page
    python scripts/classify.py evolution_dashboard       # evolution over versions as an HTML page

Reads and writes runs/{run}/evolution/ (TAXONOMY_RUN, default v2). `<task> --help` lists a task's
flags; `track` and `evolution_dashboard` take none and run at once.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

_TASKS = {
    "fetch": "taxonomy.classification.fetch",
    "embed": "taxonomy.classification.embed",
    "sample": "taxonomy.classification.sample",
    "tag": "taxonomy.classification.tag",
    "task_c_items": "taxonomy.classification.task_c_items",
    "task_c": "taxonomy.classification.task_c",
    "task_d": "taxonomy.classification.task_d",
    "maintain": "taxonomy.classification.maintain",
    "evolve": "taxonomy.classification.evolve",
    "track": "taxonomy.classification.track",
    "dag_dashboard": "taxonomy.classification.dag_dashboard",
    "evolution_dashboard": "taxonomy.classification.evolution_dashboard",
}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in _TASKS:
        sys.exit(f"usage: classify.py {{{'|'.join(_TASKS)}}} [args...]")
    task = sys.argv.pop(1)  # strip the subcommand so the target sees its own args
    import importlib

    importlib.import_module(_TASKS[task]).main()


if __name__ == "__main__":
    main()
