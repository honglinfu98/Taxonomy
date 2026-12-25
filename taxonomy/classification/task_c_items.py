"""Enumerate the DLT-Corpus items that Task C classifies: scientific papers, USPTO patents and tweets.

    python -m taxonomy.classification.task_c_items [--sources paper patent tweet] [--max-words 450]
                                                    [--tweets 10000] [--seed 7] [--raw DIR] [--out DIR]

Writes one file per source, data/dlt_corpus/items/{paper,patent,tweet}.jsonl, one item per line:

    {"id", "source", "title", "text", "year", "words", "meta"}

and items/meta.json with the counts and the parameters. The lines of a file are in a seeded random
order, so the first N lines are a uniform sample of that source and `--limit N` of the classifier is
a random subset.

Papers (ExponentialScience/DLT-Scientific-Literature, 37,440 rows in 5 shards) and patents
(ExponentialScience/DLT-Patents, 49,023 rows in 13 shards) are enumerated in full: the text is the
title plus the abstract, or the first 6,000 characters of the body when the abstract is missing or
shorter than 40 words, capped at --max-words words. Tweets (ExponentialScience/DLT-Tweets,
22,033,090 rows in 14 shards, 3.6 GB) are sampled: --tweets rows are drawn systematically across all
shards, then cut to the exact count. A tweet's id is tweet:<shard>:<row>, the convention of embed.py,
so a tweet can be found again in its shard.

Task C determines relevance at the taxonomy root for every selected item.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq

from taxonomy.classification.sample import SHARD_PREFIX, cap, patent_abstract
from taxonomy.settings import DATA

RAW = DATA / "dlt_corpus" / "raw"
OUT = DATA / "dlt_corpus" / "items"
MIN_ABSTRACT_WORDS = 40
FALLBACK_CHARS = 6000
TWEET_COLUMNS = ("tweet", "year", "language", "timestamp")


def shard_files(raw: Path, source: str) -> list[Path]:
    return sorted(raw.glob(f"{SHARD_PREFIX[source]}-*.parquet"))


def shard_number(path: Path) -> int:
    return int(path.stem.rsplit("-", 1)[1])


def year_of(value) -> int | None:
    m = re.search(r"(19|20)\d{2}", str(value or ""))
    return int(m.group(0)) if m else None


def paper_items(path: Path, max_words: int):
    """Items of one scientific-literature shard: the title plus the abstract, or the start of the body."""
    cols = ["paperId", "title", "abstract", "text", "year", "venue", "fieldsOfStudy"]
    for batch in pq.ParquetFile(path).iter_batches(batch_size=2048, columns=cols):
        for r in batch.to_pylist():
            title = (r.get("title") or "").strip()
            if not title:
                continue
            abstract = r.get("abstract") or ""
            body = abstract if len(abstract.split()) >= MIN_ABSTRACT_WORDS else (r.get("text") or "")[:FALLBACK_CHARS]
            text = cap(body, max_words)
            yield {"id": f"paper:{r['paperId']}", "source": "paper", "title": title, "text": text, "year": r.get("year"),
                   "meta": {"venue": r.get("venue") or "", "fields": r.get("fieldsOfStudy") or []}}


def patent_items(path: Path, max_words: int):
    """Items of one patent shard: the title plus the "### Abstract" section, or the start of the body."""
    cols = ["Patent Number", "Title", "text", "Date Published", "CPCI", "Assignee"]
    for batch in pq.ParquetFile(path).iter_batches(batch_size=512, columns=cols):
        for r in batch.to_pylist():
            title = (r.get("Title") or "").strip()
            if not title:
                continue
            full = r.get("text") or ""
            body = patent_abstract(full)
            if len(body.split()) < MIN_ABSTRACT_WORDS:
                body = full[:FALLBACK_CHARS]
            text = cap(body, max_words)
            yield {"id": f"patent:{r['Patent Number']}", "source": "patent", "title": title, "text": text,
                   "year": year_of(r.get("Date Published")),
                   "meta": {"cpc": r.get("CPCI") or "", "assignee": r.get("Assignee") or ""}}


def tweet_items(paths: list[Path], want: int, max_words: int, rng: random.Random):
    """`want` tweets drawn across all shards: every step-th row with a random start, then cut to `want`.

    The step is total rows / (want * 1.25), so the first pass yields about 25% more than asked for
    before the surplus is dropped at random; that keeps the sample uniform over the corpus.
    """
    total = sum(pq.ParquetFile(p).metadata.num_rows for p in paths)
    step = max(1, total // max(1, int(want * 1.25)))
    start = rng.randrange(step)
    picked, row = [], 0
    for path in paths:
        pf = pq.ParquetFile(path)
        cols = [c for c in TWEET_COLUMNS if c in pf.schema_arrow.names]
        if "tweet" not in cols:
            sys.exit(f"{path.name} has no 'tweet' column (columns: {pf.schema_arrow.names})")
        number = shard_number(path)
        for batch in pf.iter_batches(batch_size=8192, columns=cols):
            d = batch.to_pydict()
            for i, tweet in enumerate(d["tweet"]):
                if (row + i - start) % step:
                    continue
                text = cap(tweet or "", max_words)
                if not text or (d.get("language") and d["language"][i] != "en"):
                    continue
                year = d["year"][i] if "year" in d else None
                picked.append({"id": f"tweet:{number}:{row + i}", "source": "tweet", "title": "",
                               "text": text, "year": year_of(year) or year_of(d["timestamp"][i] if "timestamp" in d else None),
                               "meta": {}})
            row += len(d["tweet"])
    rng.shuffle(picked)
    return picked[:want], total


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sources", nargs="*", choices=["paper", "patent", "tweet"], default=["paper", "patent", "tweet"])
    ap.add_argument("--max-words", type=int, default=450, help="cap on the words of an item's text")
    ap.add_argument("--tweets", type=int, default=10000, help="tweets to draw from the tweet shards")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--raw", default=str(RAW), help="directory of the downloaded shards")
    ap.add_argument("--out", default=str(OUT), help="directory of the item files")
    args = ap.parse_args()
    raw, out = Path(args.raw), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    meta_path = out / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    for source in args.sources:
        paths = shard_files(raw, source)
        if not paths:
            sys.exit(f"no {source} shards in {raw}: run `python scripts/classify.py fetch --only {source}` first")
        rng = random.Random(args.seed)
        rows = None
        if source == "tweet":
            items, rows = tweet_items(paths, args.tweets, args.max_words, rng)
        else:
            reader = paper_items if source == "paper" else patent_items
            items = [it for p in paths for it in reader(p, args.max_words)]
            rng.shuffle(items)
        for it in items:
            it["words"] = len(it["text"].split())
        path = out / f"{source}.jsonl"
        with path.open("w", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
        meta[source] = {"file": path.name, "raw": str(raw.resolve()), "shards": len(paths),
                        "rows_in_shards": rows if rows is not None else len(items),
                        "items": len(items), "words_mean": round(sum(it["words"] for it in items) / len(items), 1) if items else 0,
                        "max_words": args.max_words, "seed": args.seed, "tweets_requested": args.tweets if source == "tweet" else None,
                        "written": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        meta_path.write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"{source}: {len(items)} items from {len(paths)} shards in {raw.resolve()}, "
              f"{meta[source]['words_mean']} words on average -> {path}", flush=True)


if __name__ == "__main__":
    main()
