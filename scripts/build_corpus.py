#!/usr/bin/env python3
"""Build the taxonomy corpus (corpus stage).

    python scripts/build_corpus.py        # PDFs in sources/legal/ and sources/context/ -> sources/context/taxonomy_corpus.txt

Takes no flags and runs at once. Needs `pdftotext` (poppler) on PATH. See taxonomy/establishment/README.md for the extraction spec.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from taxonomy.corpus.build_corpus import main

if __name__ == "__main__":
    main()
