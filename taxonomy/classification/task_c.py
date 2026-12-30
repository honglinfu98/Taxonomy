"""Part 2, Task C (v2): classify DLT-Corpus items by walking down the type tree of Tasks A and B.

    python -m taxonomy.classification.task_c [--text-mode excerpt|full] [--tag TAG] [--sources paper patent tweet]
                                              [--per-source N] [--limit N] [--batch 1] [--workers 8]
                                              [--effort low] [--context both] [--max-cost USD] [--dry-run]

An item first meets the 13 root types; every type it is classified under is then expanded, level by
level, until the paths end. An item may take several types at any node, so it may walk several
branches. Its labels are the ends of its paths and nothing else: the leaves of the tree it reached,
and, where a path stopped at a type that has child types, an "other" node created under that type.
The edge of an "other" node carries no weight (null): Task B weights accepted new types. An in-scope item without a matching root gets a root-level other.
Only off-topic items receive none.

Each request classifies subjects at one node. The corpus and catalogue (--context) and a fixed
numbered item group have one-hour cache breakpoints. Only the node and requested item numbers
change across branches. Use --batch 1 for a separate cache entry for each item.

Outputs in runs/{run}/classification/<tag>/:
  config.json        the parameters of the run, checked when a run is resumed
  journal.jsonl      one line per batch: node, items, the answer, usage, seconds; the run resumes from it
  labels.jsonl       one line per item: off_topic, and its labels (id, name, kind leaf|other, parent,
                     depth, confidence, evidence, path); ancestors are never labels
  traces.jsonl       one line per item: every node it was classified at and what it chose there
  other_nodes.json   the "other" nodes and edges the run created, with the items under each
  classified_dag.json  Task B nodes and edges plus other nodes, with direct item IDs on each node
  summary.json       counts, usage and cost by level, top labels, report.md the same in prose

"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from taxonomy import llm_modelflare as mf
from taxonomy.classification.task_c_items import FullItem, OUT as ITEMS, LEGACY_ITEMS, add_text_mode, items_dir
from taxonomy.classification.task_c_prompts import INSTRUCTIONS, answer_schema, item_block, user_prompt, document_parts, merge_parts, PART_CHARS
from taxonomy.establishment.term_types import quote_found
from taxonomy.llm_context import load_corpus
from taxonomy.settings import DATA, OUTPUT, ROOT

OUT = OUTPUT / "classification"
TYPES_FILE = OUTPUT / "establishment" / "types.json"                       # Task A: the types
TREE_FILE = OUTPUT / "establishment" / "taxonomy_types.v4pro.json"         # Task B: the is-a edges
ROOT_ID = "DLT taxonomy"
ROOT_DEFINITION = ("The taxonomy of distributed ledger technology and crypto-assets: every type below "
                   "is a kind of one of the root types.")
OTHER_NAME = "other"
MAX_SPLIT = 2                 # a failed batch is halved at most twice (down to a quarter)
CORPUS_TOKENS = 1_469_393     # tokens the gateway reports for taxonomy_corpus.txt (measured 2026-12-23)
RESIDUAL_WRITE = 0.025        # share of a cached prefix the gateway writes again on every request (measured)
CHARS_PER_TOKEN = 1.65        # characters per token the gateway reports for the corpus (2,430,675 / 1,469,393)


def other_id(node: str) -> str:
    """Id of the "other" node under a type: a reserved prefix, so it cannot collide with a type of Task A."""
    return f"other__{node}"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Taxonomy:
    """The types of Task A with the is-a edges of Task B, as the descent walks them."""

    def __init__(self, types_file: Path, tree_file: Path):
        a = json.loads(types_file.read_text(encoding="utf-8"))
        t = json.loads(tree_file.read_text(encoding="utf-8"))
        self.graph = t
        self.files = {"types": str(types_file), "tree": str(tree_file),
                      "types_sha256": sha256_text(types_file.read_text(encoding="utf-8")),
                      "tree_sha256": sha256_text(tree_file.read_text(encoding="utf-8"))}
        self.types = {x["id"]: x for x in a["types"]}
        self.roots = list(t["roots"])
        self.parents: dict[str, list[str]] = defaultdict(list)
        self.weight: dict[tuple[str, str], float] = {}
        for e in t["edges"]:
            self.parents[e["child"]].append(e["parent"])
            self.weight[(e["parent"], e["child"])] = float(e.get("weight") or 0.0)
        ids = set(self.types)
        if set(t["nodes"][i]["id"] for i in range(len(t["nodes"]))) != ids:
            sys.exit(f"{types_file.name} and {tree_file.name} hold different sets of types")
        if set(self.roots) - ids:
            sys.exit(f"{tree_file.name} names root types that {types_file.name} does not hold")
        self.children: dict[str, list[str]] = defaultdict(list)
        for child, ps in self.parents.items():
            for p in ps:
                self.children[p].append(child)
        for p in self.children:                       # the heaviest kind first, then by id
            self.children[p].sort(key=lambda c: (-self.weight.get((p, c), 0.0), c))
        self._depth: dict[str, int] = {}
        self._path: dict[str, list[str]] = {}
        for n in ids:
            self.depth(n)
        self._desc: dict[str, dict] = {}

    def depth(self, node: str) -> int:
        """Steps from a root type down to the type (0 for a root type)."""
        if node not in self._depth:
            if node not in self.parents:
                self._depth[node] = 0
            else:
                self._depth[node] = 1 + max(self.depth(p) for p in self.parents[node])
        return self._depth[node]

    def path(self, node: str) -> list[str]:
        """The chain of types from a root type down to the type, through its heaviest parent."""
        if node not in self._path:
            if node not in self.parents:
                self._path[node] = [node]
            else:
                p = max(self.parents[node], key=lambda q: self.weight.get((q, node), 0.0))
                self._path[node] = self.path(p) + [node]
        return self._path[node]

    def name(self, node: str) -> str:
        return ROOT_ID if node == ROOT_ID else self.types[node]["name"]

    def child_line(self, node: str) -> dict:
        t = self.types[node]
        return {"id": node, "name": t["name"], "definition": t["definition"], "aliases": t.get("aliases") or []}

    def describe(self, node: str) -> dict:
        """What the prompt needs for one node: its definition, the questions that separate its child
        types, its child types (heaviest first) and the stop option."""
        if node in self._desc:
            return self._desc[node]
        if node == ROOT_ID:
            d = {"id": ROOT_ID, "name": ROOT_ID, "definition": ROOT_DEFINITION, "facets": [],
                 "children": [self.child_line(r) for r in self.roots], "stop_id": other_id(ROOT_ID),
                 "stop_text": "other: in scope but no root type is supported", "off_topic_id": "none"}
        else:
            t = self.types[node]
            d = {"id": node, "name": t["name"], "definition": t["definition"], "facets": t.get("facets") or [],
                 "children": [self.child_line(c) for c in self.children.get(node, [])],
                 "stop_id": other_id(node),
                 "stop_text": f'other: the subject fits "{t["name"]}" but no child type is supported'}
        d["child_ids"] = [c["id"] for c in d["children"]]
        d["options"] = d["child_ids"] + (["none"] if node == ROOT_ID else []) + [d["stop_id"]]
        self._desc[node] = d
        return d

    def other_node(self, node: str) -> dict:
        """The "other" node of a type, as a node of the taxonomy (its edge has no weight yet)."""
        return {"id": other_id(node), "name": OTHER_NAME, "parent": node, "weight": None, "status": "other",
                "definition": f'A subject under "{self.name(node)}" for which no child type is supported.'}

    def catalogue_block(self) -> str:
        """Task A's types as a cached system block: the tree under each root type, one type per line."""
        lines = [f'<task_a_types source="{self.files["types"]}" count="{len(self.types)}">',
                 "The types of the taxonomy. They are grouped under their root type and indented by depth: a type is "
                 "a kind of the type one level out. Each line is id | name - definition; \"also:\" lists other names "
                 "the corpus uses for the type; \"questions:\" lists the questions that separate its child types.", ""]
        for r in self.roots:
            stack = [(r, 0)]
            while stack:
                n, depth = stack.pop()
                t = self.types[n]
                lines.append(f'{"  " * depth}{n} | {t["name"]} - {t["definition"]}')
                if t.get("aliases"):
                    lines.append(f'{"  " * depth}  also: {", ".join(t["aliases"])}')
                if t.get("facets"):
                    lines.append(f'{"  " * depth}  questions: {"; ".join(t["facets"])}')
                stack += [(c, depth + 1) for c in reversed(self.children.get(n, []))]
            lines.append("")
        lines.append("</task_a_types>")
        return "\n".join(lines)


class Journal:
    """Append-only record of every batch: the run's resume point and its usage ledger."""

    def __init__(self, path: Path):
        self.path = path
        self.entries: dict[tuple[int, str, str], dict] = {}
        self.lock = threading.Lock()
        if path.exists():
            for line in path.read_text(encoding="utf-8").split("\n"):
                if not line.strip():
                    continue
                try:
                    e = json.loads(line)
                except ValueError:
                    continue                                   # a line torn by a crash: its batch is sent again
                self.entries[(e["level"], e["node"], e["key"])] = e
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open("a", encoding="utf-8")

    def get(self, level: int, node: str, key: str) -> dict | None:
        return self.entries.get((level, node, key))

    def add(self, entry: dict) -> None:
        """Append one entry. A batch sent again (--retry-failed) keeps the usage of its earlier
        attempt, so the cost of the run counts every request."""
        key = (entry["level"], entry["node"], entry["key"])
        with self.lock:
            old = self.entries.get(key)
            if old is not None:
                entry = {**entry, "api_calls": entry.get("api_calls", 0) + old.get("api_calls", 0),
                         "usage": {k: entry["usage"].get(k, 0) + (old.get("usage") or {}).get(k, 0) for k in mf.USAGE_KEYS},
                         "attempts": old.get("attempts", 1) + 1}
            self.entries[key] = entry
            self.file.write(json.dumps(entry, ensure_ascii=False) + "\n")
            self.file.flush()

    def all(self) -> list[dict]:
        return list(self.entries.values())


def load_items(args) -> list[dict]:
    """Load distinct items in file order. Relevance is decided only at the taxonomy root."""
    items, seen = [], set()
    for tag in getattr(args, 'exclude_run', []):
        with (OUT / tag / 'labels.jsonl').open(encoding='utf-8') as f:
            seen.update(json.loads(line)['id'] for line in f)
    for source in args.sources:
        path = Path(args.items) / f"{source}.jsonl"
        if not path.exists():
            sys.exit(f"{path} is missing: run `python scripts/classify.py task_c_items --sources {source}` first")
        taken = 0
        quota = getattr(args, 'source_limits', {}).get(source, args.per_source)
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row["id"] in seen:
                    continue
                row.pop("on_topic", None)  # Older item files include obsolete screening metadata.
                seen.add(row["id"])
                if getattr(args, 'text_mode', 'full') == 'full':
                    row = FullItem(row, args.items)
                elif 'text' not in row or row.get('text_mode') == 'full':
                    raise ValueError('Excerpt mode requires the title and excerpt JSONL files')
                items.append(row)
                taken += 1
                if quota and taken >= quota:
                    break
    offset = getattr(args, 'offset', 0)
    return items[offset:][: args.limit or None]


def system_blocks(context: str, catalogue: str) -> list[dict]:
    """The system prompt: instructions, then the corpus and the Task A catalogue where asked, each
    behind a 1-hour cache breakpoint. The instructions sit before both and never change."""
    cache = {"type": "ephemeral", "ttl": "1h"}
    blocks = [{"type": "text", "text": INSTRUCTIONS}]
    if context in ("both", "corpus"):
        blocks.append({"type": "text", "text": load_corpus(), "cache_control": cache})
    if context in ("both", "catalogue"):
        blocks.append({"type": "text", "text": catalogue, "cache_control": cache})
    return blocks


def usage_of(entries: list[dict]) -> dict:
    u = Counter()
    for e in entries:
        u.update(e.get("usage") or {})
    return {k: u.get(k, 0) for k in mf.USAGE_KEYS}


def clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


class Descent:
    """Runs the levels of one run and keeps its state."""

    def __init__(self, args, tax: Taxonomy, items: list[dict], journal: Journal, system: list[dict]):
        self.args, self.tax, self.items, self.journal, self.system = args, tax, items, journal, system
        # Prompt caches match prefixes, so never repack a group when its paths diverge.
        self.position = {it["id"]: j for j, it in enumerate(items)}
        self.cl = None
        self.lock = threading.Lock()
        self.api_calls = 0
        self.stop = False                                   # set when --max-cost is reached
        self.retry = bool(args.retry_failed)                # send again the batches recorded as failed
        self.spent = mf.cost(usage_of(journal.all()), args.model)
        self.t0 = time.time()
        self.new_batches = 0

    # ------------------------------------------------------------------ one batch
    def request(self, level: int, node: str, key: str, ids: list[str]) -> dict:
        """Send one batch (twice at most) and journal it; a failed batch gets answer None."""
        desc = self.tax.describe(node)
        start = self.position[ids[0]] // self.args.batch * self.args.batch
        keys = [str(self.position[i] % self.args.batch + 1) for i in ids]
        schema = answer_schema(desc["options"], keys)
        usage, calls, answer, error = Counter(), 0, None, None
        by_item = defaultdict(list)
        for part in document_parts(self.items[start:start + self.args.batch]):
            prompt = user_prompt(desc, item_block(part), keys)
            for _ in range(2):
                answer = None
                calls += 1
                if self.cl is None:
                    self.cl = mf.client()
                try:
                    out = mf.ask(self.cl, system=self.system, user=prompt, schema=schema, model=self.args.model,
                                 effort=self.args.effort, max_tokens=1500 + 350 * len(ids))
                    usage.update(out["usage"])
                    answer, error = json.loads(out["text"])["items"], None
                except mf.BadAnswer as e:
                    usage.update(e.usage)
                    error = str(e)
                except (ValueError, KeyError, TypeError) as e:
                    error = f"malformed answer: {type(e).__name__}: {e}"[:300]
                except Exception as e:                           # the SDK has retried already
                    error = f"{type(e).__name__}: {e}"[:300]
                else:
                    # a second attempt when the answer is unusable: it covers no item, or only ids outside the options
                    if len(answer) == len(keys) and {e["item"] for e in answer if e.get("chosen")} == set(keys):
                        break
                    error = "incomplete answer: not every item was answered with the options given"
            if error:
                answer = None
                break
            for row in answer:
                by_item[row['item']].append(row)
        if answer is not None:
            answer = [merge_parts(by_item[k], desc) for k in keys]
        entry = {"level": level, "node": node, "key": key, "items": ids, "answer": answer, "error": error,
                 "usage": {k: usage.get(k, 0) for k in mf.USAGE_KEYS}, "api_calls": calls,
                 "seconds": round(time.time() - self.t0, 1), "model": self.args.model,
                 "written": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        self.journal.add(entry)
        with self.lock:
            self.api_calls += calls
            self.spent += mf.cost(entry["usage"], self.args.model)
            self.new_batches += 1
            if self.args.max_cost and self.spent >= self.args.max_cost:
                self.stop = True
        return entry

    def decide(self, level: int, node: str, key: str, ids: list[str], split: int = 0) -> dict | None:
        """The decisions for the items of one batch: from the journal when it is there, else from the API.
        None means the run stopped (--max-cost) before this batch was answered."""
        saved = self.journal.get(level, node, key)
        halves = [self.journal.get(level, node, key + s) for s in (".0", ".1")]
        if saved is not None and saved["items"] != ids:
            saved = None  # a retried ancestor changed which items reached this node
        if saved is not None and saved.get("answer") is None and any(halves):
            return self.halves(level, node, key, ids, split)          # split earlier: finish its halves
        if saved is None or (self.retry and saved.get("answer") is None):
            if self.stop:
                return None
            saved = self.request(level, node, key, ids)
        if saved.get("answer") is None and len(ids) > 1 and split < MAX_SPLIT:
            return self.halves(level, node, key, ids, split)          # failed: try the two halves
        return self.normalize(saved, node, ids)

    def halves(self, level: int, node: str, key: str, ids: list[str], split: int) -> dict | None:
        half = len(ids) // 2
        out: dict[str, dict] = {}
        for suffix, part in ((".0", ids[:half]), (".1", ids[half:])):
            if not part:
                continue
            r = self.decide(level, node, key + suffix, part, split + 1)
            if r is None:
                return None
            out.update(r)
        return out

    def normalize(self, entry: dict, node: str, ids: list[str]) -> dict:
        """The journal's answer as one decision per item: the child types it chose, or a stop."""
        desc = self.tax.describe(node)
        stop_id, child_ids = desc["stop_id"], set(desc["child_ids"])
        raw: dict[str, list] = {}
        active = {str(self.position[i] % self.args.batch + 1): i for i in ids}
        for e in entry.get("answer") or []:
            i = active.get(str(e.get("item")))
            if i is not None:
                raw.setdefault(i, []).extend(e.get("chosen") or [])
        out = {}
        for i in ids:
            chosen = raw.get(i)
            if chosen is None:
                out[i] = {"node": node, "chosen": [], "stop": False, "why": "unanswered"}
                continue
            item = self.items[self.position[i]]
            haystack = item.get('title', '') + ' ' + item['text']
            best: dict[str, dict] = {}
            ignored = []
            stop = None
            for c in chosen:
                cid = str(c.get("id", ""))
                if cid == stop_id or (node == ROOT_ID and cid == "none"):
                    if stop is None or cid == stop_id:  # prefer other to none if both appear
                        stop = c
                elif cid not in child_ids:
                    ignored.append(cid)
                else:
                    conf = clamp(float(c.get("confidence", 0) or 0))
                    ev = str(c.get("evidence", "") or "")
                    if cid not in best or conf > best[cid]["confidence"]:
                        best[cid] = {"id": cid, "confidence": round(conf, 3), "evidence": ev,
                                     "evidence_found": bool(ev) and quote_found(ev, haystack)}
            children = sorted(best.values(), key=lambda r: -r["confidence"])
            stop_conf = round(clamp(float(stop.get("confidence") or 0)), 3) if stop else None
            if children:
                if stop:
                    ignored.append(stop["id"])
                out[i] = {"node": node, "chosen": children, "stop": False, "ignored": ignored,
                          "why": "stop_with_children" if stop else "children", "stop_confidence": stop_conf}
            elif stop:
                ev = str(stop.get("evidence") or "")
                out[i] = {"node": node, "chosen": [], "stop": True, "ignored": ignored,
                          "why": "off_topic" if stop["id"] == "none" else "stop", "stop_confidence": stop_conf,
                          "evidence": ev, "evidence_found": bool(ev) and quote_found(ev, haystack)}
            elif not chosen:                              # an empty list: none of the child types applies
                out[i] = {"node": node, "chosen": [], "stop": True, "why": "empty", "ignored": ignored,
                          "stop_confidence": None}
            else:                                         # only ids outside the options: not an answer
                out[i] = {"node": node, "chosen": [], "stop": False, "why": "unanswered", "ignored": ignored,
                          "stop_confidence": None}
        return out

    # ------------------------------------------------------------------ one level
    def run_level(self, level: int, frontier: dict[str, list[str]]) -> dict[tuple[str, str], dict] | None:
        """Classify every item of every node of one level. Returns {(node, item): decision}, or None
        when the run stopped early."""
        tasks = []
        for node in sorted(frontier):
            if node != ROOT_ID and not self.tax.children.get(node):
                continue                                    # a leaf of Task A's tree: never expanded
            groups = defaultdict(list)
            for i in sorted(set(frontier[node]), key=self.position.__getitem__):
                groups[self.position[i] // self.args.batch].append(i)
            for group, ids in groups.items():
                tasks.append((node, str(group), ids))
        if not tasks:
            return {}
        pending = [t for t in tasks if self.journal.get(level, t[0], t[1]) is None
                   and not self.journal.get(level, t[0], t[1] + ".0") and not self.journal.get(level, t[0], t[1] + ".1")]
        print(f"level {level}: {len(tasks)} batches over {len(frontier)} nodes, {sum(len(set(v)) for v in frontier.values())} "
              f"item-paths; {len(tasks) - len(pending)} already on record, {len(pending)} to send", flush=True)
        decisions: dict[tuple[str, str], dict] = {}
        done, counted = 0, set()

        def work(task):
            node, key, ids = task
            return task, self.decide(level, node, key, ids)

        def collect(result):
            nonlocal done
            task, r = result
            if r is None:                                   # the run stopped before this batch was answered
                return
            node, key, _ = task
            for i, d in r.items():
                decisions[(node, i)] = d
            if (node, key) not in counted:
                counted.add((node, key))
                done += 1
            if done % self.args.progress == 0 or done == len(tasks):
                print(f"  {done}/{len(tasks)} batches, {self.api_calls} requests this run, "
                      f"${self.spent:.2f} at list price, {time.time() - self.t0:.0f}s", flush=True)

        if pending and self.api_calls == 0:
            collect(work(pending[0]))                      # the first request writes the cache the others read
        with ThreadPoolExecutor(max_workers=self.args.workers) as ex:
            for f in as_completed([ex.submit(work, t) for t in tasks]):
                try:
                    collect(f.result())
                except Exception as e:                      # keep the level's other batches going
                    print(f"  batch failed: {type(e).__name__}: {e}"[:300], file=sys.stderr, flush=True)
        missing = [t for t in tasks if (t[0], t[1]) not in counted]
        for t in missing:                                    # a batch that raised: its items stay unanswered
            for i in t[2]:
                decisions[(t[0], i)] = {"node": t[0], "chosen": [], "stop": False, "why": "unanswered"}
        if self.stop:
            print(f"stopping: the estimate reached --max-cost ${self.args.max_cost:.2f}", flush=True)
            return None
        return decisions


def run(args, descent_class=Descent, *, selected_items=None) -> int:
    if args.batch < 1:
        sys.exit("--batch must be positive")
    tax = Taxonomy(Path(args.types), Path(args.tree))
    items = load_items(args) if selected_items is None else selected_items
    print(f"Task C input: {getattr(args, 'text_mode', 'full')}")
    if not items:
        sys.exit("no items to classify")
    catalogue = tax.catalogue_block()
    system = system_blocks(args.context, catalogue)
    out_dir = OUT / args.tag
    if args.dry_run:
        return dry_run(args, tax, items, system, catalogue)
    config = {"model": args.model, "effort": args.effort, "batch": args.batch, "context": args.context,
              "sources": list(args.sources), "per_source": args.per_source, "limit": args.limit,
              "selection": "unfiltered", "text_mode": getattr(args, "text_mode", "full"), "part_chars": PART_CHARS, "items": len(items), "items_dir": str(Path(args.items).resolve()),
              "items_sha256": sha256_text("\n".join(json.dumps(it, sort_keys=True) for it in items)),
              "system_sha256": sha256_text(json.dumps(system, sort_keys=True)), **tax.files}
    if getattr(args, 'provider', None) == 'claude-code':
        config.update(provider='claude-code', reference_access='searchable local files')
    if getattr(args, "offset", 0):
        config["offset"] = args.offset
    if getattr(args, 'group_size', 10) != 10:
        config['group_size'] = args.group_size
    if getattr(args, 'source_limits', None):
        config['source_limits'] = args.source_limits
    if getattr(args, 'exclude_run', []):
        config['exclude_run'] = args.exclude_run
    cfg_path = out_dir / "config.json"
    if cfg_path.exists():
        old = json.loads(cfg_path.read_text(encoding="utf-8"))
        diff = [k for k in config if old.get(k) != config[k]]
        if diff:
            sys.exit(f"{cfg_path} was written with different settings ({', '.join(diff)}); "
                     f"resume it with those settings or use another --tag")
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(config, indent=1, ensure_ascii=False), encoding="utf-8")
    journal = Journal(out_dir / "journal.jsonl")
    d = descent_class(args, tax, items, journal, system)
    cli = getattr(args, 'provider', None) == 'claude-code'
    estimate = 'CLI billing unavailable' if cli else f'estimate so far ${d.spent:.2f}'
    print(f"items from {Path(args.items).resolve()}; types from {tax.files['types']}; tree from {tax.files['tree']}", flush=True)
    print(f"{len(items)} items, batch {args.batch}, {args.workers} workers, model {args.model} at effort {args.effort}, "
          f"context {args.context}; {len(journal.all())} batches on record; {estimate}", flush=True)

    labels: dict[str, list[dict]] = defaultdict(list)
    traces: dict[str, list[dict]] = defaultdict(list)
    off_topic: dict[str, str | None] = {it["id"]: None for it in items}
    unanswered: dict[str, list[str]] = defaultdict(list)
    complete = True
    groups = ([it["id"]] for it in items) if getattr(d, "paper_first", False) else [[it["id"] for it in items]]
    for group in groups:
        frontier = {ROOT_ID: group}
        for level in range(max(tax.depth(n) for n in tax.types) + 2):
            if not frontier:
                break
            decisions = d.run_level(level, frontier)
            if decisions is None:
                complete = False
                break
            nxt: dict[str, list[str]] = defaultdict(list)
            for (node, i) in sorted(decisions):
                dec = decisions[(node, i)]
                traces[i].append(dec)
                if dec["why"] == "unanswered":
                    unanswered[i].append(node)
                    continue
                for c in dec["chosen"]:
                    if tax.children.get(c["id"]):
                        nxt[c["id"]].append(i)
                    else:
                        labels[i].append({"id": c["id"], "name": tax.name(c["id"]), "kind": "leaf", "parent": node,
                                          "depth": tax.depth(c["id"]) + 1, "confidence": c["confidence"],
                                          "evidence": c["evidence"], "evidence_found": c["evidence_found"],
                                          "path": tax.path(c["id"])})
                if dec["stop"]:
                    if dec["why"] == "off_topic":
                        off_topic[i] = dec["why"]
                    else:
                        labels[i].append({"id": other_id(node), "name": OTHER_NAME, "kind": "other", "parent": node,
                                          "depth": tax.depth(node) + 1, "confidence": dec.get("stop_confidence"),
                                          "evidence": dec.get("evidence", ""), "evidence_found": dec.get("evidence_found"),
                                          "path": tax.path(node) + [other_id(node)]})
            frontier = nxt
        if not complete:
            break
    journal.file.close()
    entries = journal.all()
    level_stats = [level_stats_row(level, [e for e in entries if e["level"] == level], tax, args.model)
                   for level in sorted({e["level"] for e in entries})]
    for i in labels:                                       # a type reached by two paths is one label
        keep: dict[str, dict] = {}
        for l in labels[i]:
            if l["id"] not in keep or (l["confidence"] or 0) > (keep[l["id"]]["confidence"] or 0):
                keep[l["id"]] = l
        labels[i] = list(keep.values())
    if cli:
        for row in level_stats:
            row['cost_usd'] = None
    write_outputs(out_dir, args, tax, items, labels, traces, off_topic, unanswered, journal, level_stats, complete, d)
    if not complete:
        print(f"run stopped early; resume with the same command (the journal keeps every answered batch)", flush=True)
        return 3
    price_note = 'CLI billing unavailable' if cli else f'${d.spent:.2f} at list price'
    print(f"done: {sum(len(v) for v in labels.values())} labels over {sum(1 for v in labels.values() if v)} items, "
          f"{price_note}, {time.time() - d.t0:.0f}s -> {out_dir}", flush=True)
    return 0


def level_stats_row(level: int, entries: list[dict], tax: Taxonomy, model: str) -> dict:
    """Calls and usage of one level: its journal entries, including those of earlier runs."""
    u = usage_of(entries)
    return {"level": level, "nodes": len({e["node"] for e in entries}), "batches": len(entries),
            "answered": sum(1 for e in entries if e.get("answer") is not None), "failed": sum(1 for e in entries if e.get("answer") is None),
            "api_calls": sum(e.get("api_calls", 0) for e in entries), "items": sum(len(e["items"]) for e in entries),
            "max_children": max((len(tax.children.get(e["node"], [])) for e in entries), default=0), "usage": u,
            "cost_usd": round(mf.cost(u, model), 4)}


def write_outputs(out_dir: Path, args, tax: Taxonomy, items: list[dict], labels, traces, off_topic, unanswered,
                  journal: Journal, level_stats: list[dict], complete: bool, d: Descent) -> None:
    """labels.jsonl, traces.jsonl, other_nodes.json, summary.json and report.md from the state of the run."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "labels.jsonl").open("w", encoding="utf-8") as f:
        for it in items:
            i = it["id"]
            f.write(json.dumps({"id": i, "source": it["source"], "off_topic": off_topic[i] is not None,
                                "off_topic_why": off_topic[i], "labels": sorted(labels[i], key=lambda x: x["path"]),
                                "unanswered": unanswered[i]}, ensure_ascii=False) + "\n")
    with (out_dir / "traces.jsonl").open("w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps({"id": it["id"], "trace": traces[it["id"]]}, ensure_ascii=False) + "\n")
    others = Counter(l["id"] for v in labels.values() for l in v if l["kind"] == "other")
    direct = defaultdict(list)
    for i, v in labels.items():
        for l in v:
            direct[l["id"]].append(i)
    nodes = []
    for oid, n in sorted(others.items(), key=lambda kv: -kv[1]):
        node = tax.other_node(oid.removeprefix("other__"))
        nodes.append({**node, "depth": tax.depth(node["parent"]) + 1, "path": tax.path(node["parent"]) + [oid],
                      "items": n, "item_ids": sorted(direct[oid])})
    edges = [{"child": n["id"], "parent": n["parent"], "weight": None} for n in nodes]
    (out_dir / "other_nodes.json").write_text(json.dumps({
        "weight": "every edge of an 'other' node has weight null",
        "source": tax.files, "count": len(nodes),
        "nodes": nodes, "edges": edges},
        indent=1, ensure_ascii=False), encoding="utf-8")

    # Task B represents the taxonomy root implicitly. Materialise it only if an
    # other edge needs that endpoint, keeping all original edge weights intact.
    graph = dict(tax.graph)
    base = list(graph["nodes"])
    links = list(graph["edges"])
    if other_id(ROOT_ID) in direct:
        base.append({"id": ROOT_ID, "name": ROOT_ID, "definition": ROOT_DEFINITION})
        links.extend({"parent": ROOT_ID, "child": r, "weight": None} for r in tax.roots)
        graph["roots"] = [ROOT_ID]
    graph["nodes"] = [{**n, "items": len(direct[n["id"]]), "item_ids": sorted(direct[n["id"]])}
                      for n in base] + nodes
    graph["edges"] = links + edges
    graph["complete"] = complete
    (out_dir / "classified_dag.json").write_text(json.dumps(graph, ensure_ascii=False, indent=1), encoding="utf-8")

    entries = journal.all()
    u = usage_of(entries)
    n = len(items)
    all_labels = [l for v in labels.values() for l in v]
    by_source = Counter(it["source"] for it in items)
    labelled = sum(1 for it in items if labels[it["id"]])
    leaf_labels = sum(1 for l in all_labels if l["kind"] == "leaf")
    per_root = Counter(l["path"][0] for l in all_labels)
    depth_hist = Counter(l["depth"] for l in all_labels)
    top = Counter((l["id"], l["name"], l["kind"]) for l in all_labels).most_common(40)
    per_item_calls = [len(traces[it["id"]]) for it in items]
    summary = {
        "task": "C", "form": "top-down classification along the type tree of Tasks A and B",
        "provider": getattr(args, "provider", "modelflare"), "model": args.model, "effort": args.effort, "context": args.context, "batch": args.batch,
        "complete": complete, "items": n, "by_source": dict(by_source),
        "off_topic": sum(1 for v in off_topic.values() if v is not None),
        "off_topic_why": dict(Counter(v for v in off_topic.values() if v is not None)),
        "labelled_items": labelled, "unanswered_items": sum(1 for it in items if unanswered[it["id"]]),
        "labels": len(all_labels), "labels_per_item": round(len(all_labels) / n, 2) if n else None,
        "leaf_labels": leaf_labels, "other_labels": len(all_labels) - leaf_labels, "other_nodes": len(nodes),
        "evidence_found": sum(1 for l in all_labels if l["kind"] == "leaf" and l["evidence_found"]),
        "nodes_with_child_labels": len({l["id"] for l in all_labels if l["kind"] == "leaf"}),
        "nodes_in_taxonomy": len(tax.types),
        "nodes_per_item": round(sum(per_item_calls) / n, 2) if n else None,
        "labels_by_root_type": dict(per_root.most_common()), "labels_by_depth": dict(sorted(depth_hist.items())),
        "levels": level_stats, "batches": len(entries), "api_calls": sum(e.get("api_calls", 0) for e in entries),
        "failed_batches": sum(1 for e in entries if e.get("answer") is None),
        "usage": u, "cost_usd_list_price": round(mf.cost(u, args.model), 2),
        "seconds_this_run": round(time.time() - d.t0, 1),
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if summary['provider'] == 'claude-code':
        summary['cost_usd_list_price'] = None
        summary['reference_access'] = 'searchable local files'
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")

    s = summary
    lines = ["# Task C: classification by descent along the type tree", "",
             f"{s['items']} items ({', '.join(f'{k} {v}' for k, v in by_source.items())}), {s['labelled_items']} labelled, "
             f"{s['off_topic']} off-topic, {s['unanswered_items']} with an unanswered node. {s['labels']} labels "
             f"({s['labels_per_item']} per item): {s['leaf_labels']} at leaves of the taxonomy and {s['other_labels']} at "
             f"{s['other_nodes']} \"other\" nodes. {s['nodes_with_child_labels']} of the {s['nodes_in_taxonomy']} types carry a label.", "",
             f"Model {s['model']} at effort {s['effort']} through {s['provider']}; cached context: {s['context']}; batch {s['batch']}. "
             f"{s['api_calls']} requests in {s['batches']} batches, {s['failed_batches']} failed. "
             f"Usage: {u['input']:,} input, {u['cache_read']:,} cache read, "
             f"{u['cache_write_5m']:,} + {u['cache_write_1h']:,} cache write (5 min, 1 h), {u['output']:,} output tokens; "
             f"${s['cost_usd_list_price']} at configured list prices.", "",
             "| level | nodes | batches | items | requests | largest node | cost |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {l['level']} | {l['nodes']} | {l['batches']} | {l['items']} | {l['api_calls']} | {l['max_children']} children | ${l['cost_usd']} |"
              for l in level_stats]
    lines += ["", "## Labels by root type", "", "| root type | labels |", "|---|---|"]
    lines += [f"| {tax.name(r)} | {c} |" for r, c in per_root.most_common()]
    lines += ["", "## Most frequent labels", "", "| type | kind | items |", "|---|---|---|"]
    lines += [f"| {name} | {kind} | {c} |" for (_, name, kind), c in top]
    lines += ["", f"## \"other\" nodes ({len(nodes)})", "",
              "An item that reached a type with child types and matched none of them ends there. The edge of an "
              "\"other\" node has no weight; Task B weights accepted new types.", "",
              "| other node | parent | items |", "|---|---|---|"]
    lines += [f"| `{n_['id']}` | {tax.name(n_['parent'])} | {n_['items']} |" for n_ in nodes[:60]]
    if summary['provider'] == 'claude-code':
        lines = [line.replace('$None at configured list prices', 'CLI billing unavailable').replace('$None', 'n/a').replace('cached context:', 'searchable context:') for line in lines]
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def dry_run(args, tax: Taxonomy, items: list[dict], system: list[dict], catalogue: str) -> int:
    """Print the plan and the estimated cost of level 0 without sending a request."""
    desc = tax.describe(ROOT_ID)
    first = next(document_parts(items[: args.batch]))
    keys = [str(i) for i in range(1, len(first) + 1)]
    prompt = "\n".join(b["text"] for b in user_prompt(desc, item_block(first), keys))
    schema = answer_schema(desc["options"], keys)
    corpus = CORPUS_TOKENS if args.context in ("both", "corpus") else 0
    cat = round(len(catalogue) / CHARS_PER_TOKEN) if args.context in ("both", "catalogue") else 0
    prefix = corpus + cat
    price = mf.PRICES.get(args.model, mf.PRICES[mf.DEFAULT_MODEL])
    per_call = prefix * (price["cache_read"] + RESIDUAL_WRITE * price["cache_write_5m"])
    calls = math.ceil(len(items) / args.batch)
    print(f"items: {len(items)} ({dict(Counter(it['source'] for it in items))})")
    print(f"taxonomy: {len(tax.types)} types, {len(tax.roots)} root types, depth {max(tax.depth(n) for n in tax.types)}, "
          f"{len(tax.children)} types with child types")
    print(f"system blocks: {[len(b['text']) for b in system]} characters; catalogue {len(catalogue):,} characters")
    print(f"cached prefix: about {prefix:,} tokens (corpus {corpus:,} measured, catalogue {cat:,} estimated at "
          f"{CHARS_PER_TOKEN} characters per token)")
    print(f"fixed cost per request: ${per_call:.3f} (cache read + the {RESIDUAL_WRITE:.1%} the gateway writes again), "
          f"before the items, the child list and the answer")
    print(f"level 0: {calls} requests of {args.batch} items, about ${calls * per_call:.2f} fixed; "
          f"deeper levels add one request per batch of items at a type with child types")
    print(f"\n--- user message of the first batch ({len(prompt):,} characters) ---\n{prompt[:3000]}\n[...]\n{prompt[-1200:]}")
    print(f"\n--- answer schema ---\n{json.dumps(schema)[:1500]}")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default=mf.DEFAULT_MODEL)
    ap.add_argument("--effort", default="low", choices=["low", "medium", "high"])
    ap.add_argument("--batch", type=int, default=1, help="items per fixed one-hour cache group (1 for individual caching)")
    ap.add_argument("--workers", type=int, default=8, help="requests in parallel")
    ap.add_argument("--sources", nargs="*", choices=["paper", "patent", "tweet"], default=["paper", "patent", "tweet"])
    ap.add_argument('--exclude-run', action='append', default=[], help='skip IDs from this prior run before sampling; repeatable')
    ap.add_argument("--per-source", type=int, default=0, help="classify only the first N items of each source")
    ap.add_argument("--limit", type=int, default=0, help="classify only the first N items after that")
    ap.add_argument("--context", default="both", choices=["both", "corpus", "catalogue", "none"],
                    help="cached blocks of the system prompt: the corpus and the Task A catalogue")
    ap.add_argument("--max-cost", type=float, default=0.0, help="stop when the list-price estimate reaches this many USD")
    add_text_mode(ap)
    ap.add_argument("--tag", help="output folder under runs/{run}/classification/")
    ap.add_argument("--types", default=str(TYPES_FILE), help="Task A output")
    ap.add_argument("--tree", default=str(TREE_FILE), help="Task B output (the is-a edges)")
    ap.add_argument("--items", type=Path, help="directory of the enumerated items")
    ap.add_argument("--progress", type=int, default=20, help="print progress every N batches")
    ap.add_argument("--retry-failed", action="store_true",
                    help="send again the batches the journal records as failed (their earlier usage stays in the cost)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan and the cost estimate; send nothing")
    args = ap.parse_args()
    args.items = args.items or items_dir(args.text_mode)
    args.tag = args.tag or f"task_c_{args.text_mode}"
    sys.exit(run(args))


if __name__ == "__main__":
    main()
