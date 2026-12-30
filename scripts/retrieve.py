#!/usr/bin/env python3
"""Index the tagged content on the DAG and query it (Part 3).

    python scripts/retrieve.py root_dialogue                            # replay root-to-leaf paper retrieval and score rankings
    python scripts/retrieve.py index                                    # build index.pkl from every tagged iteration
    python scripts/retrieve.py query 'consensus_mechanism="proof of stake" AND privacy_enhancement' -k 10
    python scripts/retrieve.py query --text "zero-knowledge proofs for private payments" [--llm]
    python scripts/retrieve.py query --node ledger_purpose               # node card
    python scripts/retrieve.py benchmark                                # latency against flat scans, facet navigation

Reads and writes runs/{run}/retrieval/ (TAXONOMY_RUN, default v2). `<task> --help` lists a task's
flags.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

_TASKS = {
    "root_dialogue": "taxonomy.retrieval.root_dialogue",
    "index": "taxonomy.retrieval.index",
    "query": "taxonomy.retrieval.query",
    "benchmark": "taxonomy.retrieval.benchmark",
}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in _TASKS:
        sys.exit(f"usage: retrieve.py {{{'|'.join(_TASKS)}}} [args...]")
    task = sys.argv.pop(1)  # strip the subcommand so the target sees its own args
    import importlib

    importlib.import_module(_TASKS[task]).main()


if __name__ == "__main__":
    main()
