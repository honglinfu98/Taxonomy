"""Project-wide paths and the active run. Every module takes its paths from here.

`PROJECT_ROOT` is the repository root (two levels up from this file:
taxonomy/settings.py -> taxonomy -> <repo root>); `ROOT` is the same path under its short name.

    sources/legal/      legal instruments (PDF)
    sources/context/    taxonomy papers (PDF) and the derived corpus files: taxonomy_corpus.txt
                        (extended, read by every run after v1) and taxonomy_corpus_v1.txt (run v1)
    reference/, WWW/    reading material, not read by any code
    data/               downloaded DLT-Corpus shards and samples (gitignored, shared by all runs);
                        TAXONOMY_DATA overrides this location
    runs/{run}/         every result of one version of the research
    paper/tables/       LaTeX tables written by the evaluation scripts

The active run is the environment variable TAXONOMY_RUN, default "v2":

    python scripts/establish.py is_a                         # reads and writes runs/v2/
    TAXONOMY_RUN=v1 python scripts/retrieve.py query ...     # works on the frozen v1 results

runs/v1/ holds the results of the first version (git tag v1) and is not meant to be
rewritten. Only the standard library is used, so the corpus builder can import this
module without the API SDKs.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ROOT = PROJECT_ROOT

RUN = os.environ.get("TAXONOMY_RUN", "v2")
if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", RUN):
    raise SystemExit(f"TAXONOMY_RUN={RUN!r} is not a valid run name (letters, digits, '.', '_', '-')")

RUNS = ROOT / "runs"
OUTPUT = RUNS / RUN                      # results of the active run

SOURCES = ROOT / "sources"
LEGAL = SOURCES / "legal"
CONTEXT = SOURCES / "context"
# The corpus is versioned with the run. Run v1 was produced from the definitional sections
# only (about 234K tokens); every later run reads the extended corpus (826K tokens, held
# under 850K), which keeps those sections first in each document and adds further parts of the
# same PDFs and three further papers.
CORPUS_V1_FILE = CONTEXT / "taxonomy_corpus_v1.txt"
CORPUS_EXTENDED_FILE = CONTEXT / "taxonomy_corpus.txt"
CORPUS_FILE = CORPUS_V1_FILE if RUN == "v1" else CORPUS_EXTENDED_FILE

# The DLT-Corpus data: the shards in data/dlt_corpus/raw and whatever is built from them. On the
# cluster the repo root is $HPC_RUN_HOME, so this is the copy stored under /SAN; a job can also name
# the directory with TAXONOMY_DATA.
DATA = Path(os.environ.get("TAXONOMY_DATA", ROOT / "data"))
PAPER_TABLES = ROOT / "paper" / "tables"
