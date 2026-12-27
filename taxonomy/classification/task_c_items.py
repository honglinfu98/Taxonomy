"""Prepare excerpts or index complete DLT-Corpus texts for Task C without loading the corpus into memory.

    python scripts/classify.py task_c_items [--text-mode excerpt|full] [--sources paper patent tweet] [--tweets 10000]

items_excerpt/<source>.jsonl contains the previous title and 450-word excerpt.
items_full/<source>.jsonl holds shuffled metadata and byte ranges into <source>.texts.
Source IDs and seeded sampling order are preserved. Tweet IDs use global row numbers;
vector_row is the corresponding zero-based row in the individual embedding shard.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pyarrow.parquet as pq

from taxonomy.classification.sample import SHARD_PREFIX, cap, patent_abstract
from taxonomy.settings import DATA

RAW = DATA / "dlt_corpus" / "raw"
OUT = DATA / "dlt_corpus" / "items_full"
EXCERPTS = RAW.parent / 'items_excerpt'
LEGACY_ITEMS = RAW.parent / 'items'
TWEET_COLUMNS = ("tweet", "year", "language", "timestamp")


def add_text_mode(parser):
    parser.add_argument('--text-mode', choices=('excerpt', 'full'), default='full',
                        help='excerpt: previous 450-word input; full: complete available document (default)')


def items_dir(mode):
    if mode == 'full':
        return OUT
    return EXCERPTS if EXCERPTS.exists() else LEGACY_ITEMS


def excerpt(abstract, body):
    return cap(abstract if len(abstract.split()) >= 40 else body[:6000], 450)


def shard_files(raw: Path, source: str) -> list[Path]:
    return sorted(raw.glob(f"{SHARD_PREFIX[source]}-*.parquet"))


def shard_number(path: Path) -> int:
    return int(path.stem.rsplit("-", 1)[1])


def year_of(value) -> int | None:
    m = re.search(r"(19|20)\d{2}", str(value or ""))
    return int(m.group(0)) if m else None


def paper_items(path: Path, mode="full"):
    """Items of one scientific-literature shard: complete available text."""
    cols = ["paperId", "title", "text", "year", "venue", "fieldsOfStudy"]
    if mode == 'excerpt':
        cols.append('abstract')
    for batch in pq.ParquetFile(path).iter_batches(batch_size=128, columns=cols):
        for r in batch.to_pylist():
            title = (r.get("title") or "").strip()
            if not title:
                continue
            text = r.get('text') or ''
            if mode == 'excerpt':
                text = excerpt(r.get('abstract') or '', text)
            yield {"id": f"paper:{r['paperId']}", "source": "paper", "title": title, "text": text, "year": r.get("year"),
                   "meta": {"venue": r.get("venue") or "", "fields": r.get("fieldsOfStudy") or []}}


def patent_items(path: Path, mode="full"):
    """Items of one patent shard: complete patent, including claims when supplied."""
    cols = ["Patent Number", "Title", "text", "Date Published", "CPCI", "Assignee"]
    for batch in pq.ParquetFile(path).iter_batches(batch_size=64, columns=cols):
        for r in batch.to_pylist():
            title = (r.get("Title") or "").strip()
            if not title:
                continue
            text = r.get('text') or ''
            if mode == 'excerpt':
                text = excerpt(patent_abstract(text), text)
            yield {"id": f"patent:{r['Patent Number']}", "source": "patent", "title": title, "text": text,
                   "year": year_of(r.get("Date Published")),
                   "meta": {"cpc": r.get("CPCI") or "", "assignee": r.get("Assignee") or ""}}


def tweet_items(paths: list[Path], want: int, rng: random.Random):
    """`want` tweets drawn across all shards: every step-th row with a random start, then cut to `want`.

    The step is total rows / (want * 1.25), so the first pass yields about 25% more than asked for
    before the surplus is dropped at random; that keeps the sample uniform over the corpus.
    """
    total = sum(pq.ParquetFile(p).metadata.num_rows for p in paths)
    step = max(1, total // max(1, int(want * 1.25)))
    start = rng.randrange(step)
    picked, row = [], 0
    for path in paths:
        shard_start = row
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
                text = tweet or ""
                if not text.strip() or (d.get("language") and d["language"][i] != "en"):
                    continue
                year = d["year"][i] if "year" in d else None
                picked.append({"id": f"tweet:{number}:{row + i}", "source": "tweet", "title": "",
                               "text": text, "year": year_of(year) or year_of(d["timestamp"][i] if "timestamp" in d else None),
                               "meta": {"vector_row": row + i - shard_start}})
            row += len(d["tweet"])
    rng.shuffle(picked)
    return picked[:want], total


def write_index(records, source, out, rng):
    """Stream the text once; shuffle just the small index, not gigabytes of strings."""
    index = []
    with tempfile.NamedTemporaryFile(dir=out, delete=False) as body:
        for row in records:
            text = row.pop('text')
            raw = text.encode('utf-8')
            row.update(words=len(text.split()), text_mode='full', offset=body.tell(),
                       length=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            body.write(raw)
            index.append(row)
    if source != 'tweet':
        rng.shuffle(index)
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=out, delete=False) as manifest:
        for row in index:
            manifest.write(json.dumps(row, ensure_ascii=False) + '\n')
    os.replace(body.name, out / f'{source}.texts')
    os.replace(manifest.name, out / f'{source}.jsonl')
    return index


def write_excerpts(records, source, out, rng):
    rows = list(records)
    if source != 'tweet':
        rng.shuffle(rows)
    with (out / f'{source}.jsonl').open('w', encoding='utf-8') as f:
        for row in rows:
            if source == 'tweet':
                row['text'] = cap(row['text'], 450)
            row['words'] = len(row['text'].split())
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    return rows


class FullItem(dict):
    """Lazy access to an immutable document; no file paths enter the input hash."""
    def __init__(self, row, directory):
        super().__init__(row)
        self.path = Path(directory) / (self['source'] + '.texts')
        if self.get('text_mode') != 'full' or 'text' in self or not self.path.is_file():
            raise ValueError('Full text required. Run scripts/classify.py task_c_items first.')
        if not self['words']:
            raise ValueError(f'Missing full text for {self["id"]}; refusing title-only classification')

    def __missing__(self, key):
        if key != 'text':
            raise KeyError(key)
        with self.path.open('rb') as f:
            f.seek(self['offset'])
            raw = f.read(self['length'])
        if hashlib.sha256(raw).hexdigest() != self['sha256']:
            raise ValueError(f'Full text integrity check failed for {self["id"]}')
        return raw.decode('utf-8')


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    add_text_mode(ap)
    ap.add_argument("--sources", nargs="*", choices=["paper", "patent", "tweet"], default=["paper", "patent", "tweet"])
    ap.add_argument("--tweets", type=int, default=10000, help="tweets to draw from the tweet shards")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--raw", default=str(RAW), help="directory of the downloaded shards")
    ap.add_argument("--out", type=Path, help="directory of the item files")
    args = ap.parse_args()
    raw, out = Path(args.raw), args.out or (OUT if args.text_mode == 'full' else EXCERPTS)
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
            items, rows = tweet_items(paths, args.tweets, rng)
        else:
            reader = paper_items if source == "paper" else patent_items
            items = (it for p in paths for it in reader(p, args.text_mode))
        writer = write_index if args.text_mode == 'full' else write_excerpts
        items = writer(items, source, out, rng)
        path = out / f"{source}.jsonl"
        meta[source] = {"file": path.name, "raw": str(raw.resolve()), "shards": len(paths),
                        "rows_in_shards": rows if rows is not None else len(items),
                        "items": len(items), "words_mean": round(sum(it["words"] for it in items) / len(items), 1) if items else 0,
                        "text_mode": args.text_mode, "seed": args.seed, "tweets_requested": args.tweets if source == "tweet" else None,
                        "written": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        meta_path.write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"{source}: {len(items)} items from {len(paths)} shards in {raw.resolve()}, "
              f"{meta[source]['words_mean']} words on average -> {path}", flush=True)


if __name__ == "__main__":
    main()
