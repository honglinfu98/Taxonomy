#!/usr/bin/env python3
"""Build the taxonomy corpus (corpus stage).

    python scripts/build_corpus.py                        # both corpus files in sources/context/
    python scripts/build_corpus.py --profile extended     # taxonomy_corpus.txt only (826K tokens, ceiling 850K; add --count-tokens for the exact count)
    python scripts/build_corpus.py --profile definitions  # taxonomy_corpus_v1.txt only (run v1, about 234K tokens)

Runs at once. Needs `pdftotext` (poppler) on PATH. See taxonomy/establishment/README.md for the extraction spec.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from taxonomy.corpus.build_corpus import main

if __name__ == "__main__":
    main()
