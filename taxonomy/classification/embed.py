"""Embed every DLT-Corpus item as one unit vector (for neighbourhood and DBSCAN analyses).

    python -m taxonomy.classification.embed [--model sentence-transformers/all-MiniLM-L6-v2]
        [--only paper patent tweet] [--max-words 450] [--batch-size 256] [--limit N] [--out DIR] [--device cuda]
        [--shards K ...] [--deadline EPOCH] [--verify]

Papers and patents. An item is what the tagger sees: the title plus the abstract (or the start
of the body) capped at --max-words words, built by the sampler's readers, so ids and texts match
sample*.jsonl and the tags. Every English paper with a title and every patent with a title in
data/dlt_corpus/raw/ is embedded, on-topic or not; `on_topic` records the sampler's keyword filter.

Tweets (`--only tweet`, after `fetch --only tweet`). The text is the `tweet` field as published,
with no cleaning. There are 22 million of them, so the output is one file per shard, written
through a memory map: a job that stops (at --deadline, a Unix time, or at the scheduler's time
limit) leaves its progress in the shard's meta file, and the next call continues from there.
--shards picks shard numbers, so shards can be embedded by parallel jobs. --verify checks that
every shard is complete and writes tweets/meta.json; it loads no model.

One vector per text. The model reads at most `max_seq_length` word pieces (256 for
all-MiniLM-L6-v2), which is shorter than many items, so a longer text is cut into consecutive
windows at word boundaries, every window is embedded, and the vector is the mean of the window
vectors weighted by their token counts, scaled to unit length. No text is dropped.
Vectors are L2-normalised, so the Euclidean distance d and the cosine c obey d^2 = 2 - 2c.

Outputs (default data/dlt_corpus/embeddings/<model name>/, shared by all runs, gitignored):
  vectors.npy   float32 array (N, dim), row i is the unit vector of item i (papers, then patents)
  items.jsonl   line i: row, id, source, title, year, words, tokens, windows, on_topic
  meta.json     model, dimension, counts per source, skipped rows, norms check, device, time
  tweets/vectors-000NN.npy   float32 (rows of raw/twt-000NN.parquet, dim); row i is the unit vector
                             of row i of that shard, so the id of a tweet is tweet:<NN>:<row>
  tweets/tokens-000NN.npy    int32 token count per row; a row with 0 tokens has the zero vector
  tweets/meta-000NN.json     rows, rows_done, complete, counts, norms check, device, time
  tweets/meta.json           written by --verify: totals over all shards
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from taxonomy.classification.sample import KEYWORDS, cap, paper_items, patent_items, shards
from taxonomy.settings import DATA, ROOT

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMB = DATA / "dlt_corpus" / "embeddings"
TWEET_TEXT = "the `tweet` field as published, no cleaning"
LONG_TEXTS = "consecutive windows at word boundaries; token-weighted mean of window vectors, rescaled to unit length"


def item_text(it: dict, max_words: int) -> tuple[str, str]:
    """(capped body, text to embed): the title and the capped body, as the tagger reads them."""
    body = cap(it["body"], max_words)
    return body, (it["title"] + "\n" + body).strip()


def windows(text: str, offsets: list[tuple[int, int]], size: int) -> list[tuple[str, int]]:
    """Cut `text` into consecutive pieces of at most `size` tokens, never inside a word.
    `offsets` are the character spans of its tokens. Returns (piece, token count) pairs."""
    n = len(offsets)
    if n <= size:
        return [(text, n)]
    out, start = [], 0
    while start < n:
        end = min(start + size, n)
        if end < n:
            e = end
            # a token glued to its predecessor continues a word (or its punctuation): do not cut there
            while e > start + size // 2 and offsets[e][0] == offsets[e - 1][1]:
                e -= 1
            end = e
        out.append((text[offsets[start][0]: offsets[end - 1][1]], end - start))
        start = end
    return out


def embed_block(model, texts: list[str], batch_size: int) -> tuple[np.ndarray, list[int], list[int]]:
    """Unit vectors of `texts` (one row each), their token counts and their window counts.
    A text with no tokens gets the zero vector."""
    tok = model.tokenizer
    size = int(model.max_seq_length) - 2                  # room for [CLS] and [SEP]
    plain = dict(add_special_tokens=False, truncation=False, return_attention_mask=False, return_token_type_ids=False)
    n_tokens = [len(ids) for ids in tok(texts, **plain)["input_ids"]]
    long = [i for i, n in enumerate(n_tokens) if n > size]
    offsets = {}
    if long:                                              # character offsets only where a cut is needed
        enc = tok([texts[i] for i in long], return_offsets_mapping=True, **plain)
        offsets = dict(zip(long, enc["offset_mapping"]))
    pieces, weights, owner, n_windows = [], [], [], []
    for i, text in enumerate(texts):
        ws = windows(text, offsets[i], size) if i in offsets else [(text, n_tokens[i])]
        n_windows.append(len(ws))
        for piece, w in ws:
            pieces.append(piece)
            weights.append(w)
            owner.append(i)
    e = model.encode(pieces, batch_size=batch_size, normalize_embeddings=True, convert_to_numpy=True,
                     show_progress_bar=False).astype(np.float32)
    out = np.zeros((len(texts), e.shape[1]), dtype=np.float64)
    np.add.at(out, np.asarray(owner), e * np.asarray(weights, dtype=np.float64)[:, None])
    norm = np.linalg.norm(out, axis=1, keepdims=True)
    out /= np.where(norm == 0, 1.0, norm)
    return out.astype(np.float32), n_tokens, n_windows


def write_json(path: Path, obj: dict) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def shown(path: Path) -> str:
    return str(path.relative_to(ROOT) if path.is_relative_to(ROOT) else path)


# --------------------------------------------------------------------------- papers and patents

def embed_items(args, model, dim: int, device: str, gpu: str | None, versions: dict, out_dir: Path, sources: list[str]) -> None:
    kw = re.compile(KEYWORDS, re.I)
    t0 = time.time()
    vectors, rows, pending = [], [], []
    counts = {s: {"items": 0, "on_topic": 0, "multi_window": 0, "empty": 0} for s in sources}

    def flush() -> None:
        if not pending:
            return
        vecs, n_tok, n_win = embed_block(model, [p["embed"] for p in pending], args.batch_size)
        for p, nt, nw in zip(pending, n_tok, n_win):
            rows.append({"row": len(rows), "id": p["id"], "source": p["source"], "title": p["title"], "year": p["year"],
                         "words": p["words"], "tokens": nt, "windows": nw, "on_topic": p["on_topic"]})
            counts[p["source"]]["multi_window"] += nw > 1
        vectors.append(vecs)
        pending.clear()
        print(f"  {len(rows)} items embedded ({time.time() - t0:.0f}s)", flush=True)

    for source in sources:
        reader = paper_items if source == "paper" else patent_items
        taken = 0
        for shard in shards(source):
            for it in reader(shard):
                if args.limit and taken >= args.limit:
                    break
                body, text = item_text(it, args.max_words)
                if not text:
                    counts[source]["empty"] += 1
                    continue
                on_topic = bool(kw.search(it["title"] + " " + body))
                pending.append({"id": it["id"], "source": source, "title": it["title"], "year": it["year"],
                                "words": len(body.split()), "on_topic": on_topic, "embed": text})
                counts[source]["items"] += 1
                counts[source]["on_topic"] += on_topic
                taken += 1
                if len(pending) >= args.block:
                    flush()
            if args.limit and taken >= args.limit:
                break
        flush()
        print(f"{source}: {counts[source]}", flush=True)

    x = np.concatenate(vectors, axis=0) if vectors else np.zeros((0, dim), dtype=np.float32)
    norms = np.linalg.norm(x.astype(np.float64), axis=1)
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        sys.exit(f"duplicate item ids: {len(ids) - len(set(ids))}")
    if len(x) and (abs(norms - 1.0).max() > 1e-4 or not np.isfinite(x).all()):
        sys.exit(f"vectors are not unit length: norm range {norms.min():.6f} to {norms.max():.6f}")

    tmp = out_dir / "vectors.npy.part"
    with open(tmp, "wb") as f:
        np.save(f, x)
    os.replace(tmp, out_dir / "vectors.npy")
    tmp = out_dir / "items.jsonl.part"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, out_dir / "items.jsonl")
    meta = {"model": args.model, "dim": int(dim), "max_seq_length": int(model.max_seq_length), "normalised": True,
            "long_items": LONG_TEXTS,
            "text": f"title + newline + body capped at {args.max_words} words (abstract, or the start of the full text when the abstract has under 40 words)",
            "items": len(rows), "by_source": counts, "limit": args.limit or None,
            "norm_min": float(norms.min()) if len(x) else None, "norm_max": float(norms.max()) if len(x) else None,
            "dtype": str(x.dtype), "shape": list(x.shape), "device": device, "gpu": gpu, "versions": versions,
            "seconds": round(time.time() - t0, 1), "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "files": {"vectors": "vectors.npy", "items": "items.jsonl"}}
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    span = f"norms {meta['norm_min']:.6f} to {meta['norm_max']:.6f}" if len(x) else "no items"
    print(f"{len(rows)} unit vectors of dimension {dim} ({span}) in {meta['seconds']}s -> {shown(out_dir)}/vectors.npy, items.jsonl, meta.json")


# --------------------------------------------------------------------------- tweets

def shard_number(shard: Path) -> int:
    return int(shard.stem.rsplit("-", 1)[1])


def tweet_files(tw_dir: Path, k: int) -> tuple[Path, Path, Path]:
    return tw_dir / f"vectors-{k:05d}.npy", tw_dir / f"tokens-{k:05d}.npy", tw_dir / f"meta-{k:05d}.json"


def check_norms(vec, tok, step: int = 1, chunk: int = 200_000) -> dict:
    """Norms of every `step`-th row: unit length where the row has tokens, zero where it has none."""
    lo, hi, bad, seen = np.inf, -np.inf, 0, 0
    idx = np.arange(0, len(vec), step)
    for a in range(0, len(idx), chunk):
        rows = idx[a: a + chunk]
        x = np.asarray(vec[rows] if step > 1 else vec[rows[0]: rows[-1] + 1], dtype=np.float64)
        t = np.asarray(tok[rows])
        norms = np.linalg.norm(x, axis=1)
        full = t > 0
        bad += int((~np.isfinite(norms)).sum()) + int((np.abs(norms[full] - 1.0) > 1e-4).sum()) + int((norms[~full] != 0).sum())
        if full.any():
            lo, hi = min(lo, float(norms[full].min())), max(hi, float(norms[full].max()))
        seen += len(rows)
    return {"rows_checked": seen, "bad": bad, "norm_min": None if lo == np.inf else lo, "norm_max": None if hi == -np.inf else hi}


def embed_tweet_shard(shard: Path, tw_dir: Path, embed, dim: int, size: int, base: dict, args) -> str:
    """Embed one shard into tw_dir. `embed(texts)` returns (vectors, token counts, window counts).
    Returns "present", "done" or "deadline"."""
    import pyarrow.parquet as pq

    k = shard_number(shard)
    vec_path, tok_path, meta_path = tweet_files(tw_dir, k)
    vec_part, tok_part = vec_path.with_name(vec_path.name + ".part"), tok_path.with_name(tok_path.name + ".part")
    pf = pq.ParquetFile(shard)
    n = min(pf.metadata.num_rows, args.limit) if args.limit else pf.metadata.num_rows
    same = {"shard": shard.name, "rows": n, "model": base["model"], "dim": dim, "limit": args.limit or None}
    meta = read_json(meta_path)
    matches = all(meta.get(key) == val for key, val in same.items())
    if matches and meta.get("complete") and vec_path.exists() and tok_path.exists():
        print(f"{shard.name}: present ({n} rows)", flush=True)
        return "present"

    start, spent = 0, 0.0
    if matches and not meta.get("complete") and vec_part.exists() and tok_part.exists() and 0 < meta.get("rows_done", 0) <= n:
        vec = np.lib.format.open_memmap(vec_part, mode="r+")
        tok = np.lib.format.open_memmap(tok_part, mode="r+")
        if vec.shape == (n, dim) and tok.shape == (n,):
            start, spent = int(meta["rows_done"]), float(meta.get("seconds", 0.0))
            print(f"{shard.name}: continuing at row {start} of {n}", flush=True)
    if start == 0:
        vec = np.lib.format.open_memmap(vec_part, mode="w+", dtype=np.float32, shape=(n, dim))
        tok = np.lib.format.open_memmap(tok_part, mode="w+", dtype=np.int32, shape=(n,))

    def save(done: int, complete: bool, extra: dict | None = None) -> None:
        write_json(meta_path, {**same, **base, "rows_done": done, "complete": complete,
                               "seconds": round(spent + time.time() - t0, 1),
                               "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"), **(extra or {})})

    t0 = time.time()
    done, slowest, row = start, 0.0, 0
    for batch in pf.iter_batches(batch_size=args.block, columns=["tweet"]):
        texts = batch.column(0).to_pylist()
        first, row = row, row + len(texts)
        if row <= start:
            continue                                      # embedded by an earlier call
        if first < start:
            texts, first = texts[start - first:], start
        if first + len(texts) > n:
            texts = texts[: n - first]
        if not texts:
            break
        tb = time.time()
        vecs, n_tok, _ = embed([t if isinstance(t, str) else "" for t in texts])
        vec[first: first + len(texts)] = vecs
        tok[first: first + len(texts)] = n_tok
        vec.flush()
        tok.flush()
        done = first + len(texts)
        save(done, False)
        slowest = max(slowest, time.time() - tb)
        rate = (done - start) / max(time.time() - t0, 1e-9)
        print(f"  {shard.name}: {done}/{n} rows ({rate:.0f} tweets/s)", flush=True)
        if done >= n:
            break
        if args.deadline and time.time() + 2 * slowest + 60 > args.deadline:
            print(f"{shard.name}: stopped at the deadline with {done} of {n} rows; run again to continue", flush=True)
            return "deadline"
    if done != n:
        sys.exit(f"{shard.name}: read {done} rows, expected {n}")

    check = check_norms(vec, tok)
    if check["bad"]:
        sys.exit(f"{shard.name}: {check['bad']} rows are not unit vectors (norms {check['norm_min']} to {check['norm_max']})")
    counts = {"empty": int((np.asarray(tok) == 0).sum()), "multi_window": int((np.asarray(tok) > size).sum()),
              "tokens_mean": round(float(np.asarray(tok).mean()), 2), "tokens_max": int(np.asarray(tok).max())}
    del vec, tok
    os.replace(vec_part, vec_path)
    os.replace(tok_part, tok_path)
    save(n, True, {**counts, "norm_min": check["norm_min"], "norm_max": check["norm_max"],
                   "files": {"vectors": vec_path.name, "tokens": tok_path.name}})
    print(f"{shard.name}: {n} vectors, {counts}, norms {check['norm_min']:.6f} to {check['norm_max']:.6f} -> {shown(vec_path)}", flush=True)
    return "done"


def embed_tweets(args, model, dim: int, device: str, gpu: str | None, versions: dict, out_dir: Path) -> None:
    tw_dir = out_dir / "tweets"
    tw_dir.mkdir(parents=True, exist_ok=True)
    todo = [s for s in shards("tweet") if not args.shards or shard_number(s) in args.shards]
    if not todo:
        sys.exit(f"no tweet shard matches --shards {args.shards}")
    base = {"model": args.model, "max_seq_length": int(model.max_seq_length), "normalised": True, "text": TWEET_TEXT,
            "long_items": LONG_TEXTS, "dtype": "float32", "device": device, "gpu": gpu, "host": socket.gethostname(),
            "versions": versions}
    size = int(model.max_seq_length) - 2
    states = {}
    for shard in todo:
        if args.deadline and time.time() + 120 > args.deadline:
            states[shard.name] = "deadline"
            continue
        states[shard.name] = embed_tweet_shard(shard, tw_dir, lambda texts: embed_block(model, texts, args.batch_size),
                                               dim, size, base, args)
    left = [name for name, state in states.items() if state == "deadline"]
    print(f"tweets: {len(states) - len(left)} of {len(states)} shards complete"
          + (f"; unfinished: {' '.join(left)} (run again to continue)" if left else ""), flush=True)


def verify_tweets(out_dir: Path) -> None:
    """Check every tweet shard against its vectors and write tweets/meta.json. Loads no model."""
    import pyarrow.parquet as pq

    tw_dir = out_dir / "tweets"
    per_shard, problems, total = [], [], {"rows": 0, "empty": 0, "multi_window": 0, "seconds": 0.0}
    lo, hi, dims, models = np.inf, -np.inf, set(), set()
    all_shards = shards("tweet")
    if not all_shards:
        sys.exit(f"no tweet shards in {DATA / 'dlt_corpus' / 'raw'}")
    for shard in all_shards:
        k = shard_number(shard)
        vec_path, tok_path, meta_path = tweet_files(tw_dir, k)
        n = pq.ParquetFile(shard).metadata.num_rows
        meta = read_json(meta_path)
        if not (meta.get("complete") and vec_path.exists() and tok_path.exists()):
            problems.append(f"{shard.name}: not complete ({meta.get('rows_done', 0)} of {n} rows)")
            continue
        vec, tok = np.load(vec_path, mmap_mode="r"), np.load(tok_path, mmap_mode="r")
        if vec.shape[0] != n or tok.shape != (n,) or meta.get("rows") != n or vec.dtype != np.float32:
            problems.append(f"{shard.name}: {n} rows in the shard, vectors {vec.shape} {vec.dtype}, tokens {tok.shape}")
            continue
        check = check_norms(vec, tok, step=97)
        if check["bad"]:
            problems.append(f"{shard.name}: {check['bad']} of {check['rows_checked']} sampled rows are not unit vectors")
        lo, hi = min(lo, check["norm_min"]), max(hi, check["norm_max"])
        dims.add(int(vec.shape[1]))
        models.add(meta.get("model"))
        empty, multi = int((np.asarray(tok) == 0).sum()), int(meta.get("multi_window", 0))
        per_shard.append({"shard": shard.name, "vectors": vec_path.name, "tokens": tok_path.name, "rows": n, "empty": empty,
                          "multi_window": multi, "tokens_mean": meta.get("tokens_mean"), "tokens_max": meta.get("tokens_max"),
                          "seconds": meta.get("seconds"), "gpu": meta.get("gpu"), "host": meta.get("host")})
        total["rows"] += n
        total["empty"] += empty
        total["multi_window"] += multi
        total["seconds"] += float(meta.get("seconds") or 0)
        print(f"{shard.name}: {n} rows, {empty} empty, sampled norms {check['norm_min']:.6f} to {check['norm_max']:.6f}", flush=True)
    if len(dims) > 1 or len(models) > 1:
        problems.append(f"shards disagree: dimensions {sorted(dims)}, models {sorted(map(str, models))}")
    if problems:
        sys.exit("tweet embeddings are not complete:\n  " + "\n  ".join(problems))
    first = read_json(tweet_files(tw_dir, shard_number(all_shards[0]))[2])
    meta = {"model": first.get("model"), "dim": dims.pop(), "max_seq_length": first.get("max_seq_length"), "normalised": True,
            "text": TWEET_TEXT, "long_items": LONG_TEXTS, "dtype": "float32", "shards": len(per_shard),
            "tweets": total["rows"], "empty": total["empty"], "multi_window": total["multi_window"],
            "id": "tweet:<shard number>:<row>; row i of vectors-000NN.npy is row i of raw/twt-000NN.parquet",
            "empty_rows": "a row with 0 tokens holds the zero vector; drop rows where tokens == 0 before clustering",
            "norm_min_sampled": lo, "norm_max_sampled": hi, "norm_sample": "every 97th row (each shard job checked every row)",
            "embed_seconds": round(total["seconds"], 1), "versions": first.get("versions"),
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"), "by_shard": per_shard}
    write_json(tw_dir / "meta.json", meta)
    print(f"{total['rows']} tweet vectors of dimension {meta['dim']} in {len(per_shard)} shards "
          f"({total['empty']} empty rows, sampled norms {lo:.6f} to {hi:.6f}) -> {shown(tw_dir)}/meta.json")


# --------------------------------------------------------------------------- entry point

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--only", nargs="*", choices=["paper", "patent", "tweet"], default=["paper", "patent"])
    ap.add_argument("--max-words", type=int, default=450, help="cap on the body of a paper or patent, as in the sampler")
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--block", type=int, default=4096, help="texts tokenised and embedded per block")
    ap.add_argument("--limit", type=int, default=0, help="embed only the first N items of each source, or the first N rows of each tweet shard (smoke test)")
    ap.add_argument("--out", default="", help="output folder (default data/dlt_corpus/embeddings/<model name>)")
    ap.add_argument("--device", default=None, help="cuda, cpu or mps (default: cuda when available)")
    ap.add_argument("--shards", nargs="*", type=int, default=[], help="tweet shard numbers to embed (default: all)")
    ap.add_argument("--deadline", type=float, default=0, help="Unix time: stop embedding tweets cleanly before it, keeping the progress")
    ap.add_argument("--verify", action="store_true", help="check the tweet shards and write tweets/meta.json; no model is loaded")
    args = ap.parse_args()

    out_dir = Path(args.out) if args.out else EMB / args.model.rsplit("/", 1)[-1]
    if args.verify:
        verify_tweets(out_dir)
        return
    for source in args.only:
        if not shards(source):
            sys.exit(f"no {source} shards in {DATA / 'dlt_corpus' / 'raw'}: run python -m taxonomy.classification.fetch"
                     + (" --only tweet" if source == "tweet" else "") + " first")
    import sentence_transformers
    import torch
    from sentence_transformers import SentenceTransformer

    device = args.device or ("cuda" if torch.cuda.is_available() else "cpu")
    out_dir.mkdir(parents=True, exist_ok=True)
    model = SentenceTransformer(args.model, device=device)
    dim = int(model.encode(["dimension probe"], convert_to_numpy=True).shape[1])
    if not getattr(model.tokenizer, "is_fast", False):
        sys.exit("the model's tokenizer has no character offsets (not a fast tokenizer); long items cannot be windowed")
    gpu = torch.cuda.get_device_name(0) if device == "cuda" else None
    versions = {"torch": torch.__version__, "sentence_transformers": sentence_transformers.__version__, "numpy": np.__version__}
    print(f"model {args.model} on {device}" + (f" ({gpu})" if gpu else "")
          + f": dim {dim}, max_seq_length {model.max_seq_length} -> {out_dir}", flush=True)

    items = [s for s in args.only if s != "tweet"]
    if items:
        embed_items(args, model, dim, device, gpu, versions, out_dir, items)
    if "tweet" in args.only:
        embed_tweets(args, model, dim, device, gpu, versions, out_dir)


if __name__ == "__main__":
    main()
