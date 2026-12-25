"""Download the DLT-Corpus shards (scientific literature, USPTO patents, tweets) from Hugging Face.

    python -m taxonomy.classification.fetch [--only paper patent tweet] [--force]

Writes data/dlt_corpus/raw/sci-0000N.parquet (5 shards of ExponentialScience/DLT-Scientific-Literature)
and pat-000NN.parquet (13 shards of ExponentialScience/DLT-Patents), the layout the sampler and
the embedder read. `--only tweet` adds twt-000NN.parquet (14 shards of ExponentialScience/DLT-Tweets,
3.6 GB); the tweets are left out by default because the tagging pipeline does not read them.
A shard already present with the size the server reports is skipped; a download goes to a .part
file first, so an interrupted run leaves no truncated shard behind. After downloading, every
shard is opened and its rows are counted and shown beside a reference size: the DLT-Corpus paper
for papers and patents (37,440 and 49,023; the patent dataset on Hugging Face held 49,025 rows
on 2026-12-19), the Hugging Face dataset card for tweets (22,033,090). Only the standard library
and pyarrow are used.
"""
from __future__ import annotations

import argparse
import os
import ssl
import sys
import time
import urllib.request

import pyarrow.parquet as pq

from taxonomy.classification.sample import DATASET_SIZE, RAW, SHARD_PREFIX

BASE = "https://huggingface.co/datasets/ExponentialScience/{repo}/resolve/main/data/train-{i:05d}-of-{n:05d}.parquet"
SOURCES = {"paper": ("DLT-Scientific-Literature", 5), "patent": ("DLT-Patents", 13), "tweet": ("DLT-Tweets", 14)}
REFERENCE = {"paper": (DATASET_SIZE["paper"], "the DLT-Corpus paper"), "patent": (DATASET_SIZE["patent"], "the DLT-Corpus paper"),
             "tweet": (22033090, "the Hugging Face dataset card")}


def ssl_context() -> ssl.SSLContext:
    """Verified TLS context: certifi when it is installed, else $SSL_CERT_FILE, else the system bundle.
    A Python.org build on macOS ships without a CA bundle, so without certifi the bare default
    context fails every download with CERTIFICATE_VERIFY_FAILED."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    if os.environ.get("SSL_CERT_FILE"):
        return ssl.create_default_context()
    for f in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt"):
        if os.path.exists(f):
            return ssl.create_default_context(cafile=f)
    return ssl.create_default_context()


def remote_size(url: str, ctx: ssl.SSLContext) -> int | None:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "dlt-corpus-fetch"})
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
            n = r.headers.get("Content-Length")
            return int(n) if n else None
    except Exception:  # noqa: BLE001
        return None


def download(url: str, dest, ctx: ssl.SSLContext, retries: int = 4) -> int:
    part = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dlt-corpus-fetch"})
            with urllib.request.urlopen(req, context=ctx, timeout=120) as r, open(part, "wb") as f:
                n = 0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    n += len(chunk)
            os.replace(part, dest)
            return n
        except Exception as e:  # noqa: BLE001
            print(f"  attempt {attempt}/{retries} failed: {type(e).__name__}: {e}", file=sys.stderr)
            time.sleep(5 * attempt)
    raise SystemExit(f"could not download {url}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", nargs="*", choices=list(SOURCES), default=["paper", "patent"])
    ap.add_argument("--force", action="store_true", help="download again even when a shard of the right size exists")
    args = ap.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    ctx = ssl_context()
    t0 = time.time()
    total_bytes = 0
    for source in args.only:
        (repo, n), prefix = SOURCES[source], SHARD_PREFIX[source]
        rows = 0
        for i in range(n):
            url = BASE.format(repo=repo, i=i, n=n)
            dest = RAW / f"{prefix}-{i:05d}.parquet"
            size = remote_size(url, ctx)
            if dest.exists() and not args.force and size is not None and dest.stat().st_size == size:
                print(f"{dest.name}: present ({size / 1e6:.0f} MB)")
            else:
                t = time.time()
                got = download(url, dest, ctx)
                total_bytes += got
                print(f"{dest.name}: downloaded {got / 1e6:.0f} MB in {time.time() - t:.0f}s"
                      + ("" if size in (None, got) else f"  (server reported {size} bytes)"))
            rows += pq.ParquetFile(dest).metadata.num_rows
        print(f"{source}: {n} shards, {rows} rows ({REFERENCE[source][1]} reports {REFERENCE[source][0]})")
    size = sum(p.stat().st_size for p in RAW.glob("*.parquet"))
    print(f"downloaded {total_bytes / 1e9:.2f} GB in {time.time() - t0:.0f}s; {RAW} now holds {size / 1e9:.2f} GB")


if __name__ == "__main__":
    main()
