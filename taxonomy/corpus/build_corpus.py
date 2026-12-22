"""Build the Claude-API-ready corpus for term-type extraction.

Run from the repo root with the venv active (pdftotext from poppler must be on PATH):

    python -m taxonomy.corpus.build_corpus                        # both profiles
    python -m taxonomy.corpus.build_corpus --profile extended     # one profile
    python -m taxonomy.corpus.build_corpus --profile extended --count-tokens   # exact count, limit enforced

Two profiles, both as XML-tagged <document> blocks:

  definitions  sources/context/taxonomy_corpus_v1.txt (about 234K tokens, 24 documents): the
               definitions / glossary sections of every PDF in sources/legal/ plus three
               papers of sources/context/ (PAPERS). This is the corpus of run v1 and is never
               changed.
  extended     sources/context/taxonomy_corpus.txt (27 documents, at most TOKEN_LIMIT = 850,000
               tokens): the same sections, first and unchanged in every document, followed by
               further parts of the same legal PDFs (recitals, scope, classification,
               authorisation and conduct provisions, substantive chapters of guidance and
               reports), and then the other three papers of sources/context/
               (PAPERS_EXTENDED) as documents 25-27. Read by every run after v1.

Documents 1-24 have the same indexes in both profiles, and the labels and text of their
definitional sections are identical, so a citation made against one verifies against the
other. What is taken from each PDF is specified in taxonomy/corpus/sources.py (SOURCES,
PAPERS, EXTENDED, PAPERS_EXTENDED).

Token figures printed without --count-tokens are estimates: 2.88 characters per token for the
definitions corpus (the ratio billed in the Task A run of 2026-10-25 on claude-haiku-5-5) and
CHARS_PER_TOKEN_EXTENDED for the extended one (counted on claude-fable-5-2). With
--count-tokens the extended corpus is counted by the API (free; ANTHROPIC_API_KEY in .env) and
is not written when it is above TOKEN_LIMIT.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from taxonomy.corpus.pdf_text import clean, pdf_to_lines, resolve
from taxonomy.corpus.sources import EXTENDED, PAPERS, PAPERS_EXTENDED, SOURCES
from taxonomy.settings import CONTEXT, CORPUS_EXTENDED_FILE, CORPUS_V1_FILE, LEGAL

CHARS_PER_TOKEN = 2.88   # billed ratio of the definitions corpus (Task A run, claude-haiku-5-5)
CHARS_PER_TOKEN_EXTENDED = 2.95   # extended corpus on claude-fable-5-2 (count_tokens, 2026-12-22)
TOKEN_LIMIT = 850_000    # ceiling of the extended corpus, in tokens of COUNT_MODEL (user, 2026-12-22)
COUNT_MODEL = "claude-fable-5-2"   # the model of Task A, whose tokenizer the limit is measured in

PREAMBLE = (
    '<context_corpus purpose="source material for extracting cryptocurrency / DLT term types for a taxonomy">\n'
    "<readme>\n"
    "This corpus has two kinds of documents. Documents of type taxonomy_framework and\n"
    "domain_corpus_paper are academic papers (reference lists removed) that propose\n"
    "classification dimensions for blockchains and crypto-assets. Documents of type\n"
    "legal_instrument are the definitions articles, glossaries, classification criteria\n"
    "and business-model descriptions from statutes, regulations and standard-setter\n"
    "guidance in the EU, UK, US and international bodies (FATF, Basel, FSB, IOSCO, UN,\n"
    "Council of Europe). Each document is split into labelled sections. Text is machine-\n"
    "extracted from PDF: tables may read as one value per line and some words carry\n"
    "typesetting breaks. Cite documents by their index and section label.\n"
    "</readme>\n\n"
)


PREAMBLE_EXTENDED = (
    '<context_corpus purpose="source material for extracting cryptocurrency / DLT types for a taxonomy">\n'
    "<readme>\n"
    "This corpus has three groups of documents. Documents of type taxonomy_framework and\n"
    "domain_corpus_paper are academic papers (reference lists removed) that propose\n"
    "classification dimensions for blockchains and crypto-assets. Documents of type\n"
    "legal_instrument are statutes, regulations and standard-setter guidance from the EU,\n"
    "the UK, the US and international bodies (FATF, Basel, FSB, IOSCO, UN, Council of\n"
    "Europe). Each legal instrument opens with its definitional sections: the definitions\n"
    "articles, glossaries, classification criteria and business-model descriptions. Further\n"
    "sections of the same instrument follow where it is specific to crypto-assets: recitals,\n"
    "scope, and the provisions and chapters that apply the definitions to classes of assets,\n"
    "actors and activities. Supervisory, penalty, transitional and final provisions are left\n"
    "out. The last documents are further academic papers, given as their body text without\n"
    "front matter, endnotes, reference lists and appendices. Those of type domain_study treat\n"
    "one part of the domain: crypto-enabled cybercrime, and research on the environmental,\n"
    "social and governance aspects of distributed ledgers. The document of type method_paper\n"
    "studies how language models learn taxonomies and has no crypto-asset or DLT subject\n"
    "matter. Each document is split into labelled sections. Text is machine-extracted from\n"
    "PDF: tables may read as one value per line and some words carry typesetting breaks. Cite\n"
    "documents by their index and section label.\n"
    "</readme>\n\n"
)

# profile -> (output file, preamble, whether the EXTENDED ranges are appended)
PROFILES = {
    "definitions": (CORPUS_V1_FILE, PREAMBLE, False),
    "extended": (CORPUS_EXTENDED_FILE, PREAMBLE_EXTENDED, True),
}


def extract_sections(pdf: Path, layout: bool, ranges) -> list[tuple[str, str]]:
    if not pdf.exists():
        sys.exit(f"missing {pdf}")
    lines = pdf_to_lines(pdf, layout)
    spans = [(*resolve(lines, start, end), label) for start, end, label in ranges]
    labels = [label for _, _, label in spans]
    if len(set(labels)) != len(labels):
        sys.exit(f"{pdf.name}: duplicate section label")
    taken = sorted(spans)
    for (s1, e1, l1), (s2, e2, l2) in zip(taken, taken[1:]):
        if s2 < e1:
            sys.exit(f"{pdf.name}: sections overlap: {l1!r} (lines {s1 + 1}-{e1}) and {l2!r} (lines {s2 + 1}-{e2})")
    for s, e, label in spans:
        if not 0 <= s < e <= len(lines):
            sys.exit(f"{pdf.name}: {label!r} is outside the document (lines {s + 1}-{e} of {len(lines)})")
    return [(label, clean(lines[s:e], layout)) for s, e, label in spans]


def legal_meta(title: str, pdf: Path) -> dict[str, str]:
    jurisdiction, instrument = [p.strip() for p in title.split("|", 1)]
    year = re.search(r"(?<!\d)(19|20)\d{2}(?!\d)", pdf.name) or re.search(r"(19|20)\d{2}", instrument)
    return {"type": "legal_instrument", "jurisdiction": jurisdiction, "title": instrument,
            "year": year.group(0) if year else "", "source_file": pdf.name}


def attr(s: str) -> str:
    return s.replace('"', "'")


def render(index: int, meta: dict[str, str], sections: list[tuple[str, str]]) -> str:
    attrs = " ".join(f'{k}="{attr(v)}"' for k, v in meta.items())
    body = "\n\n".join(f'<section label="{attr(label)}">\n{text}\n</section>' for label, text in sections)
    return f'<document index="{index}" {attrs}>\n{body}\n</document>'


def rejoin(text: str) -> str:
    """Join the words that a soft hyphen (U+00AD) splits at a line end, as in the two-column
    journal typesetting of the papers in PAPERS_EXTENDED."""
    return re.sub("\u00ad[ \t]*\n\\s*", "", text)


def build(extended: bool = True) -> list[tuple[dict[str, str], list[tuple[str, str]]]]:
    """Return (metadata, sections) for every document: the papers of PAPERS first, then the
    legal instruments. With extended, the EXTENDED ranges of a legal PDF follow its
    definitional sections and the papers of PAPERS_EXTENDED come last."""
    docs = []
    for stem, meta, ranges in PAPERS:
        pdf = CONTEXT / f"{stem}.pdf"
        docs.append(({**meta, "source_file": pdf.name}, extract_sections(pdf, False, ranges)))
    for stem, title, layout, ranges in SOURCES:
        pdf = LEGAL / f"{stem}.pdf"
        more = EXTENDED.get(stem, []) if extended else []
        docs.append((legal_meta(title, pdf), extract_sections(pdf, layout, [*ranges, *more])))
    for stem, meta, ranges in (PAPERS_EXTENDED if extended else []):
        pdf = CONTEXT / f"{stem}.pdf"
        secs = [(label, rejoin(text)) for label, text in extract_sections(pdf, False, ranges)]
        docs.append(({**meta, "source_file": pdf.name}, secs))
    return docs


def count_tokens(text: str, model: str = COUNT_MODEL) -> int:
    """The exact length of `text` in tokens of `model` (API call, free of charge)."""
    from taxonomy.llm_context import client   # imported here: the builder itself needs no SDK
    return client().messages.count_tokens(model=model, messages=[{"role": "user", "content": text}]).input_tokens


def corpus_text(profile: str) -> tuple[str, list]:
    """The text of one profile and its documents, without writing anything."""
    _, preamble, extended = PROFILES[profile]
    docs = build(extended)
    rendered = [render(i, meta, secs) for i, (meta, secs) in enumerate(docs, start=1)]
    return preamble + "\n\n".join(rendered) + "\n</context_corpus>\n", docs


def write(profile: str, count: bool = False) -> None:
    """Build one profile and write it. The extended profile is held to TOKEN_LIMIT: with
    `count` its exact length is taken from the API and the file is not written above the
    limit; without it the length is an estimate and a figure above the limit is a warning."""
    out = PROFILES[profile][0]
    text, docs = corpus_text(profile)
    limited = profile == "extended"
    tokens = len(text) / (CHARS_PER_TOKEN_EXTENDED if limited else CHARS_PER_TOKEN)
    how = "about"
    if limited and count:
        tokens, how = count_tokens(text), f"exactly ({COUNT_MODEL})"
        if tokens > TOKEN_LIMIT:
            sys.exit(f"[{profile}] {tokens:,} tokens on {COUNT_MODEL} is above the limit of {TOKEN_LIMIT:,}: "
                     f"{out} was not written; shorten the ranges in taxonomy/corpus/sources.py")
    out.write_text(text, encoding="utf-8")

    total = 0
    for meta, secs in docs:
        words = sum(len(t.split()) for _, t in secs)
        total += words
        label = f"{meta['jurisdiction']} | {meta['title']}" if "jurisdiction" in meta else meta["title"]
        print(f"{words:7d} words  {len(secs):2d} sections  {label}")
    print(f"TOTAL [{profile}] {total} words, {len(text):,} characters, {how} {tokens:,.0f} tokens"
          + (f" of at most {TOKEN_LIMIT:,}" if limited else "")
          + f", {sum(len(s) for _, s in docs)} sections in {len(docs)} documents -> {out}")
    if limited and not count and tokens > TOKEN_LIMIT:
        print(f"WARNING: the estimate is above the limit of {TOKEN_LIMIT:,} tokens; run with --count-tokens for the exact count",
              file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", choices=[*PROFILES, "all"], default="all")
    ap.add_argument("--count-tokens", action="store_true",
                    help=f"count the extended corpus on {COUNT_MODEL} and refuse to write it above {TOKEN_LIMIT:,} tokens")
    args = ap.parse_args()
    unknown = set(EXTENDED) - {stem for stem, *_ in SOURCES}
    if unknown:
        sys.exit(f"EXTENDED names PDFs that SOURCES does not: {sorted(unknown)}")
    CONTEXT.mkdir(exist_ok=True)
    for profile in (PROFILES if args.profile == "all" else [args.profile]):
        write(profile, count=args.count_tokens)


if __name__ == "__main__":
    main()
