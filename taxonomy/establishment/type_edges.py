"""Task B runner: the is-a edges of Task A's taxonomy, weighted by token likelihood.

    python -m taxonomy.establishment.type_edges [--model deepseek-v4-pro] [--mode choice|each] [--orders 5]
        [--per-question 18] [--workers 16] [--only ROOT,ROOT] [--limit N] [--tag TAG] [--off-peak]
        [--balance-wait HOURS] [--dry-run]

Task A (type_nodes.py) wrote the nodes: root types and, under each, types with a definition, the
terms that name them and their facet questions. Task B weighs the is-a edges between them. Its
context is the corpus and the output of Task A, and its questions follow the taxonomy of that
output (the user's design of 2026-12-21).

The taxonomy of Task A's output (`draft_tree`). Task A writes each definition as the nearest
broader class followed by the property that sets the type apart, so a type sits under the type
of its root whose name its definition opens with ("An illicit finance risk that ..." sits under
illicit finance risk), and under its root type when the definition opens with no other type.

The questions. An edge is the statement "One kind of 'Y' is 'X'": the child type X stands last,
so its likelihood is that of the token after "One kind of 'Y' is" (the user's wording of
2026-12-22). One parent type Y at a time, from each root type down through every type that has
types under it, the types X directly under Y are listed, each under a one-character label. A
parent with more types than --per-question has them dealt into groups of equal size, drawn anew
for every order. The weight of an edge is read from the tokens of the answer; the model never
states a probability. Two answer forms (--mode):

  choice   The default. The answer is made to start with the sentence "One kind of 'Y' is [" and
           the next token is the label of one child type, which stands for its name (a name
           takes several tokens, and the API returns the distribution of one). The weight of the
           edge X -> Y is the probability of the label of X at that token, renormalised over the
           labels of the question. No other option is offered, so the weights of the types under
           one parent sum to 1: a weight is the share of X among its siblings and falls as their
           number grows. A group of g of the n types holds the share g/n of the parent's mass. A
           type that is alone under its parent has the weight 1 and is not asked about.
           `relative` is the weight times n (1.0 is an even share).
  each     Every statement is marked with the JSON literal true or false. The weight of the edge
           X -> Y is the probability of `true` at the token that writes the value of its
           statement: each edge has its own weight between 0 and 1, and a type that does not
           belong under the parent gets a low one.

Each question is asked --orders times with the list in a different seeded order and the
readings are averaged, which cancels a preference for a label or a place in the list.

How the request follows DeepSeek's API documentation (api-docs.deepseek.com):
- `logprobs` with `top_logprobs` 20, the maximum, returns the alternatives at every output token.
  The values true and false and the one-character labels are single tokens. In "choice" a
  question has at most 19 child types, so that every label fits in the 20 alternatives of the
  token; a label outside them counts as zero. Only generated tokens have log probabilities, so
  the sentence itself is sent and the token after it is read.
- "choice" uses chat prefix completion: the answer is made to start with "One kind of 'Y' is [",
  so the label is the first token generated.
- "each" uses JSON Output (`response_format` json_object): the prompt names JSON and shows the
  format, and an empty answer, which the documentation warns of, is asked again once.
- Thinking is disabled (it is on by default), so the answer starts at once; temperature stays at
  the default 1.0, at which the reported distribution is the one sampled from.
- Context caching: the system message is the instructions, the corpus and the whole output of
  Task A, byte-identical in every call and in both forms; the parent type and the statements
  come after it. The first calls are sent one at a time until one reads 90% of its prompt from
  the cache.

Outputs in runs/{run}/establishment/ (with --tag TAG: edges.TAG.json and so on):
  edges.json           per parent type: the weight of every type under it and the checks of
                       every call; in the choice form `raw_sum`, the sum of the weights before
                       the last renormalisation (1 when every call was read)
  edges.csv            child, parent, weight, relative, siblings, depth, root: one row per edge
  taxonomy_types.json  the taxonomy: nodes (types), weighted is-a edges, root types
  edges.md             the whole tree under its root, "DLT taxonomy", with the weight of every edge
  taxonomy_tree.html   the same tree as a page (python scripts/establish.py tree)

`--render` writes taxonomy_types.json, edges.md and edges.csv again from a saved edges.json,
without calling the API.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from taxonomy import llm_deepseek as deepseek
from taxonomy.establishment.is_a import LABELS, _tok
from taxonomy.establishment.prompts import (TASK_B_CHILD, TASK_B_EACH_FORMAT, TASK_B_EDGE_CATALOGUE_FOOTER,
                                            TASK_B_EDGE_CATALOGUE_HEADER, TASK_B_EDGE_INSTRUCTIONS, TASK_B_EDGE_PROMPTS,
                                            TASK_B_EDGE_ROOT_FOOTER, TASK_B_EDGE_ROOT_HEADER, TASK_B_OPENING, TASK_B_OPTION,
                                            TASK_B_SHOWN, TASK_B_STATEMENT)
from taxonomy.establishment.type_nodes import JSON_OUT as TYPES_JSON
from taxonomy.settings import OUTPUT

OUT_DIR = OUTPUT / "establishment"
MODES = ("choice", "each")
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
TOP_LOGPROBS = 20         # the most alternatives DeepSeek returns per token
PER_TOKEN = 4.66          # characters per DeepSeek token on this corpus (Task A run of 2026-12-21: 2.32M characters, 497K tokens)
COLD_CALLS = 5            # calls sent in sequence that may miss the cache before the run stops
TAXONOMY_NAME = "DLT taxonomy"   # the root of the tree: the root types of Task A sit under it, by edges that are not weighed
ARTICLES = ("a", "an", "the")
KIND_OF = ("kind", "type", "form", "class", "category", "variant", "sort", "subset")
NOT_MODIFIERS = {"a", "an", "the", "of", "for", "that", "which", "who", "whose", "in", "on", "to", "by", "with", "within", "from",
                 "under", "at", "or", "and", "as", "is", "are", "than", "other", "not"}


WEIGHT = {"choice": "probability of the label of X as the next token after the sentence \"One kind of 'Y' is [\", renormalised "
                    "over the labels of the question and averaged over the orders; the weights of the types under one parent sum "
                    "to 1; relative = weight x siblings",
          "each": "probability of `true` at the token that writes the value of the statement \"One kind of 'Y' is 'X'\", averaged "
                  "over the orders; each edge has its own weight between 0 and 1"}


def paths(tag: str = "") -> dict:
    dot = f".{tag}" if tag else ""
    return {"json": OUT_DIR / f"edges{dot}.json", "csv": OUT_DIR / f"edges{dot}.csv",
            "taxonomy": OUT_DIR / f"taxonomy_types{dot}.json", "md": OUT_DIR / f"edges{dot}.md"}


# ---------------------------------------------------------------- the taxonomy of Task A's output
def _words(s: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).split()


def draft_tree(data: dict) -> dict[str, str]:
    """The parent of every type that is not a root type, read from Task A's definitions.

    A definition opens with the nearest broader class. After a leading article (and "kind of",
    "type of" and the like) the opening is matched against the types of the same root: a name may
    start within the first three words when only modifiers precede it ("A redeemable wrapped
    crypto-asset that ..."), an alias only at the first word. The earliest match wins, then the
    longest, then a name over an alias. A type whose definition opens with no other type sits
    under its root type, as does one that would close a loop."""
    by_id = {t["id"]: t for t in data["types"]}
    parent: dict[str, str] = {}
    for rid in data["roots"]:
        types = [t for t in data["types"] if t["root"] == rid]
        terms = [(w, t["id"], k == 0) for t in types
                 for k, w in enumerate(map(_words, [t.get("name", "")] + list(t.get("aliases") or []))) if w]
        for x in types:
            if x.get("is_root"):
                continue
            w = _words(x.get("definition", ""))
            if w and w[0] in ARTICLES:
                w = w[1:]
            if len(w) > 2 and w[0] in KIND_OF and w[1] == "of":
                w = w[3:] if w[2] in ARTICLES else w[2:]
            best = None
            for term, tid, is_name in terms:
                if tid == x["id"]:
                    continue
                for start in range(3 if is_name else 1):
                    if w[start:start + len(term)] == term and not NOT_MODIFIERS & set(w[:start]):
                        key = (start, -len(term), not is_name)
                        if best is None or key < best[0]:
                            best = (key, tid)
                        break
            parent[x["id"]] = best[1] if best else rid
    for x in list(parent):                                   # definitions that name each other in a loop: cut at the root type
        seen, y = {x}, parent[x]
        while y not in data["roots"]:
            if y in seen:
                parent[x] = by_id[x]["root"]
                break
            seen.add(y)
            y = parent[y]
    return parent


def parents_in_order(data: dict, parent: dict[str, str]) -> list[dict]:
    """Every type that has types under it, root type first and then level by level down its tree,
    with the types directly under it in Task A's order."""
    kids: dict[str, list[str]] = {}
    for t in data["types"]:
        if not t.get("is_root"):
            kids.setdefault(parent[t["id"]], []).append(t["id"])
    out = []
    for rid in data["roots"]:
        level, depth = [rid], 0
        while level:
            below = []
            for y in level:
                if kids.get(y):
                    out.append({"parent": y, "children": kids[y], "root": rid, "depth": depth})
                    below += kids[y]
            level, depth = below, depth + 1
    return out


def plan(data: dict, per_question: int, only: list[str] | None = None, limit: int = 0, mode: str = "choice") -> list[dict]:
    """The parent types a run weighs, each with the number of questions per order. In the choice
    form a parent with one type under it needs no question: that type's share is 1."""
    out, taken = [], {}
    for q in parents_in_order(data, draft_tree(data)):
        if (only and q["root"] not in only) or (limit and taken.get(q["root"], 0) >= limit):
            continue
        taken[q["root"]] = taken.get(q["root"], 0) + 1
        n = len(q["children"])
        out.append({**q, "questions": 0 if mode == "choice" and n == 1 else math.ceil(n / per_question)})
    return out


# ---------------------------------------------------------------- the prompt
def record(t: dict) -> dict:
    """What Task B sees of a type: no citations, and no root or parent field."""
    return {"id": t["id"], "name": t.get("name", ""), "definition": t.get("definition", ""),
            "aliases": t.get("aliases") or [], "facets": t.get("facets") or []}


def catalogue_block(data: dict) -> str:
    """The output of Task A as it stands in the system message: every root type with its types."""
    by_id = {t["id"]: t for t in data["types"]}
    parts = [TASK_B_EDGE_CATALOGUE_HEADER.format(n_roots=len(data["roots"]), n_types=len(data["types"]) - len(data["roots"]))]
    for rid in data["roots"]:
        rows = [by_id[rid]] + [t for t in data["types"] if t["root"] == rid and not t.get("is_root")]
        parts.append(TASK_B_EDGE_ROOT_HEADER.format(root_id=rid, root_name=by_id[rid].get("name", rid))
                     + "\n".join(json.dumps(record(t), ensure_ascii=False) for t in rows) + TASK_B_EDGE_ROOT_FOOTER)
    return "".join(parts) + TASK_B_EDGE_CATALOGUE_FOOTER


def context(data: dict, corpus: bool = True) -> str:
    """The system message, the same in every call: instructions, corpus, output of Task A."""
    return deepseek.system_text(TASK_B_EDGE_INSTRUCTIONS, [catalogue_block(data)], corpus=corpus)


def groups(y: str, children: list[str], order: int, seed: int, per_question: int) -> list[list[str]]:
    """The questions about parent `y` in one order: its child types shuffled and dealt into the
    fewest groups of at most `per_question`, of sizes that differ by at most one."""
    rng = random.Random(f"{seed}:{y}:{order}")
    ids = list(children)
    rng.shuffle(ids)
    g = math.ceil(len(ids) / per_question)
    return [ids[i::g] for i in range(g)]


def opening(y: dict) -> str:
    """The sentence "One kind of 'Y' is [": the start of the answer in the choice form. The token
    that follows it is the label of a child type."""
    return TASK_B_OPENING.format(y=y.get("name", y["id"]))


def option_line(label: str, oid: str, y: dict, by_id: dict[str, dict], mode: str = "choice") -> str:
    x = by_id[oid]
    if mode == "choice":
        return TASK_B_CHILD.format(label=label, name=x.get("name", oid), id=oid, definition=x.get("definition", ""))
    return TASK_B_OPTION.format(label=label, id=oid, definition=x.get("definition", ""),
                                statement=TASK_B_STATEMENT.format(x=x.get("name", oid), y=y.get("name", y["id"])))


def prompt_for(y: dict, ids: list[str], n: int, by_id: dict[str, dict], mode: str = "choice") -> str:
    m = len(ids)
    labels = LABELS[:m]
    return TASK_B_EDGE_PROMPTS[mode].format(
        parent=json.dumps(record(y), ensure_ascii=False, indent=1), n=n, shown=TASK_B_SHOWN.format(m=m) if m < n else "",
        options="\n".join(option_line(lab, o, y, by_id, mode) for lab, o in zip(labels, ids)),
        **({"format": ", ".join(TASK_B_EACH_FORMAT.format(label=lab) for lab in labels)} if mode == "each"
           else {"opening": opening(y)}))


def label_probs(tokens: list[dict], labels: dict[str, str], start: str = "") -> dict | None:
    """Probability of every child type at the token that follows the sentence "One kind of 'Y' is [".

    `tokens` is the response's logprobs.content, `labels` maps label -> type id and `start` is the
    sentence sent as the start of the answer. The API returns log probabilities for the generated
    tokens only, so the token read is the first one; if the output repeats `start`, it is the token
    that holds the first character after it. Each returned alternative counts for label L when,
    after the part of the token that precedes the label, it spells L, optionally followed by the
    closing bracket. Returns {"p": {type id: probability}, "sampled": type id written or None,
    "p_other": mass on alternatives that spell no label, "p_unseen": mass outside the returned
    alternatives}, or None when no token was generated."""
    text, spans = "", []
    for t in tokens:
        piece = _tok(t)
        spans.append((len(text), len(text) + len(piece)))
        text += piece
    pos = len(start) if start and text.startswith(start) else 0
    i = next((j for j, (a, b) in enumerate(spans) if a <= pos < b), None)
    if i is None:
        return None
    lead = text[spans[i][0]:pos]

    def label_of(piece: str) -> str | None:
        if not piece.startswith(lead):
            return None
        lab = piece[len(lead):].split("]", 1)[0].strip()
        return lab if lab in labels else None

    p: dict[str, float] = {}
    other = seen = 0.0
    for alt in tokens[i].get("top_logprobs") or []:
        q = math.exp(alt.get("logprob", -9999.0))
        seen += q
        lab = label_of(_tok(alt))
        if lab is None:
            other += q
        else:
            p[labels[lab]] = p.get(labels[lab], 0.0) + q
    sampled = label_of(_tok(tokens[i]))
    return {"p": p, "sampled": labels[sampled] if sampled else None, "p_other": other, "p_unseen": max(0.0, 1.0 - seen)}


def truth_probs(tokens: list[dict], labels: dict[str, str]) -> dict[str, dict]:
    """Probability of `true` for every statement, at the token that writes its value.

    `tokens` is the response's logprobs.content and `labels` maps label -> type id. For each
    '"L":' in the decoded output the token holding the first character of the value is located;
    each of its returned alternatives counts as true or as false when, after the part of the token
    that precedes the value (a merged space, say), it spells that literal or its beginning.
    Returns {type id: {"p": P(true) renormalised over the two literals, "written": the value
    written, "p_other": mass on alternatives that spell neither}}. A label whose value is missing
    or unreadable is left out."""
    text, spans = "", []
    for t in tokens:
        piece = _tok(t)
        spans.append((len(text), len(text) + len(piece)))
        text += piece
    out: dict[str, dict] = {}
    for m in re.finditer(r'"([A-Za-z0-9])"\s*:\s*', text):
        oid = labels.get(m.group(1))
        pos = m.end()
        i = next((j for j, (a, b) in enumerate(spans) if a <= pos < b), None)
        if oid is None or oid in out or i is None:
            continue
        lead = text[spans[i][0]:pos]

        def literal(piece: str) -> bool | None:
            if not piece.startswith(lead):
                return None
            v = re.match(r"[a-z]*", piece[len(lead):].strip().strip('"').lower()).group(0)
            if v and ("true".startswith(v) or v.startswith("true")):
                return True
            if v and ("false".startswith(v) or v.startswith("false")):
                return False
            return None

        yes = no = other = 0.0
        for alt in tokens[i].get("top_logprobs") or []:
            p = math.exp(alt.get("logprob", -9999.0))
            v = literal(_tok(alt))
            if v is None:
                other += p
            elif v:
                yes += p
            else:
                no += p
        if yes + no > 0:
            out[oid] = {"p": yes / (yes + no), "written": literal(_tok(tokens[i])), "p_other": other}
    return out


def ask(system: str, y: dict, ids: list[str], n: int, by_id: dict[str, dict], model: str, mode: str = "choice", *, chat=None) -> dict:
    """One question in one order. "choice": the probability of every child type at the token after
    the sentence "One kind of 'Y' is [", under "choice". "each": the probability of `true` for
    every statement, under "truth"."""
    labels = dict(zip(LABELS, ids))
    messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt_for(y, ids, n, by_id, mode)}]
    if mode == "choice":
        start = opening(y)
        resp = (chat or deepseek.chat)(messages, model=model, max_tokens=4, temperature=1.0, logprobs=True, top_logprobs=TOP_LOGPROBS,
                             assistant_prefix=start)
        ch = resp["choices"][0]
        tokens = ((ch.get("logprobs") or {}).get("content")) or []
        return {"stop_reason": ch.get("finish_reason"), "usage": deepseek.usage_row(resp.get("usage") or {}),
                "choice": label_probs(tokens, labels, start)}
    usage = dict.fromkeys(USAGE_KEYS, 0)
    for _ in range(2):                                       # JSON Output may return an empty answer: ask once more
        resp = (chat or deepseek.chat)(messages, model=model, max_tokens=12 * len(ids) + 24, temperature=1.0, logprobs=True,
                             top_logprobs=TOP_LOGPROBS, json_mode=True)
        ch = resp["choices"][0]
        for key, v in deepseek.usage_row(resp.get("usage") or {}).items():
            usage[key] += v
        truth = truth_probs(((ch.get("logprobs") or {}).get("content")) or [], labels)
        if truth:
            break
    return {"stop_reason": ch.get("finish_reason"), "usage": usage, "truth": truth}


# ---------------------------------------------------------------- the run
def run_task_b(data: dict, *, model: str, mode: str = "choice", orders: int = 5, per_question: int = 18, workers: int = 16,
               seed: int = 0, only: list[str] | None = None, limit: int = 0,
               corpus: bool = True, warm_share: float = 0.9,
               reviewed_groups: list[dict] | None = None, chat=None) -> tuple[list[dict], dict]:
    """Weigh the types under every parent type; return (one record per parent, usage)."""
    by_id = {t["id"]: t for t in data["types"]}
    system = context(data, corpus)
    # Maintenance supplies the reviewed edges, never re-infers parents from definition wording.
    todo = plan(data, per_question, only, limit, mode) if reviewed_groups is None else reviewed_groups
    usage = dict.fromkeys(USAGE_KEYS, 0)
    failed: list[str] = []
    lock = threading.Lock()                                 # usage and progress are written from several threads
    state = {"warm": False, "cold": 0, "done": 0}
    t0 = time.time()

    def call(y: dict, ids: list[str], n: int) -> dict:
        r = ask(system, y, ids, n, by_id, model, mode, chat=chat)
        u = r["usage"]
        with lock:
            for key in USAGE_KEYS:
                usage[key] += u.get(key) or 0
        if not state["warm"]:                                # only while the calls are still sent one at a time
            n_prompt = u["input_tokens"] + u["cache_read_input_tokens"]
            share = u["cache_read_input_tokens"] / n_prompt if n_prompt else 0.0
            print(f"warm-up: {u['input_tokens']:,} uncached input tokens, {u['cache_read_input_tokens']:,} read from cache "
                  f"({share:.1%}; {time.time() - t0:.0f}s)", file=sys.stderr, flush=True)
            if share >= warm_share:
                state["warm"] = True
            else:
                state["cold"] += 1
                if state["cold"] >= COLD_CALLS:
                    raise SystemExit(f"{COLD_CALLS} calls sent in sequence did not read the prompt from DeepSeek's cache; "
                                     "stopped before the parallel calls")
                time.sleep(max(5.0, u["input_tokens"] / 5000))
        return r

    def weigh(q: dict) -> dict:
        y, kids = by_id[q["parent"]], q["children"]
        n = len(kids)
        acc, seen = dict.fromkeys(kids, 0.0), dict.fromkeys(kids, 0)
        checks = []
        alone = mode == "choice" and n == 1                  # one type under the parent: its share is 1, nothing to ask
        for o in range(0 if alone else orders):
            for ids in groups(y["id"], kids, o, seed, per_question):
                m = len(ids)
                info = {"order": o, "statements": m}
                checks.append(info)
                try:
                    r = call(y, ids, n)
                except Exception as e:                       # one failed call must not discard the calls already paid for
                    failed.append(y["id"])
                    info["error"] = f"{type(e).__name__}: {str(e)[:160]}"
                    print(f"  FAILED {y['id']} (order {o + 1}): {info['error']}", file=sys.stderr, flush=True)
                    continue
                if mode == "each":
                    truth = r["truth"]
                    if not truth:
                        info.update(stop_reason=r["stop_reason"], error="no value read from the answer")
                        continue
                    for x in ids:
                        if x in truth:
                            acc[x] += truth[x]["p"]
                            seen[x] += 1
                    info.update(read=len(truth), true=sum(1 for v in truth.values() if v["written"] is True),
                                p_other=round(max(v["p_other"] for v in truth.values()), 6))
                    continue
                c = r["choice"]
                total = sum(c["p"].values()) if c else 0.0
                if total <= 0:
                    info.update(stop_reason=r["stop_reason"], error="no label at the token after the sentence")
                    continue
                share = m / n                                # the part of the parent's mass that this group holds
                for x in ids:
                    acc[x] += share * c["p"].get(x, 0.0) / total     # renormalised over the labels: a group sums to its share
                    seen[x] += 1
                info.update(sampled=c["sampled"], p_labels=round(total, 6), p_other=round(c["p_other"], 6),
                            p_unseen=round(c["p_unseen"], 6), labels_read=sum(1 for x in ids if x in c["p"]))
        with lock:
            state["done"] += 1
            if state["done"] % 25 == 0 or state["done"] == len(todo):
                print(f"{state['done']}/{len(todo)} parent types weighed ({time.time() - t0:.0f}s)", file=sys.stderr, flush=True)
        weights = {x: 1.0 if alone else acc[x] / seen[x] if seen[x] else None for x in kids}
        raw_sum = None
        if mode == "choice":
            # Every order deals all the types under the parent into groups whose shares sum to 1, so the
            # averages sum to 1 when every call was read. A failed call leaves its types with fewer
            # orders; the weights are then brought back to a sum of 1 over the types that were read.
            read = [w for w in weights.values() if w is not None]
            raw_sum = round(sum(read), 6) if read else None
            if read and sum(read) > 0:
                weights = {x: None if w is None else w / sum(read) for x, w in weights.items()}
        children = []
        for x in kids:
            w = weights[x]
            children.append({"child": x, "name": by_id[x].get("name", ""), "weight": None if w is None else round(w, 6),
                             "relative": None if w is None or mode == "each" else round(w * n, 4), "orders": seen[x]})
        return {"parent": y["id"], "name": y.get("name", ""), "root": q["root"], "depth": q["depth"], "children": children,
                "raw_sum": raw_sum, "calls": len(checks), "checks": checks}

    # Warm the cache before fanning out. DeepSeek stores the prefix that requests share once it has
    # seen it in more than one of them, and a prompt of this size takes minutes to store (on
    # 2026-12-21, 120K of 497K tokens were readable 10 seconds after the first request and all of
    # them four minutes later). So parent types are weighed one at a time, each uncached call
    # followed by a pause of a second per 5,000 uncached tokens, until a call reads `warm_share`
    # of its prompt from the cache; the run stops if COLD_CALLS calls have not.
    results = []
    while todo[len(results):] and not state["warm"]:
        results.append(weigh(todo[len(results)]))
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        results += list(ex.map(weigh, todo[len(results):]))
    usage["failed_calls"] = len(failed)
    return results, usage


def taxonomy(data: dict, results: list[dict], mode: str = "choice", *, parent_map=None) -> dict:
    """The taxonomy written out: every type with its parent, and every is-a edge with its weight.
    An edge under a parent that this run did not weigh (--only, --limit) has no weight."""
    by_id = {t["id"]: t for t in data["types"]}
    parent = draft_tree(data) if parent_map is None else parent_map
    siblings: dict[str, int] = {}
    for y in parent.values():
        siblings[y] = siblings.get(y, 0) + 1
    weighed = {(c["child"], r["parent"]): c for r in results for c in r["children"]}

    def depth(x: str) -> int:
        return 0 if x in data["roots"] else 1 + depth(parent[x])

    edges = []
    for t in data["types"]:
        if t.get("is_root"):
            continue
        x, y = t["id"], parent[t["id"]]
        c = weighed.get((x, y), {})
        edges.append({"child": x, "parent": y, "weight": c.get("weight"), "relative": c.get("relative"), "siblings": siblings[y],
                      "depth": depth(x), "root": t["root"],
                      "statement": TASK_B_STATEMENT.format(x=t.get("name", x), y=by_id[y].get("name", y))})
    return {"name": TAXONOMY_NAME, "relation": "is-a", "mode": mode,
            "weights": WEIGHT[mode],
            "roots": data["roots"],
            "nodes": [{"id": t["id"], "name": t.get("name", ""), "root": t["root"], "is_root": bool(t.get("is_root")),
                       "parent": parent.get(t["id"]), "definition": t.get("definition", ""), "facets": t.get("facets") or []}
                      for t in data["types"]],
            "edges": edges,
            "parents": [{"parent": r["parent"], "root": r["root"], "depth": r["depth"], "children": len(r["children"]),
                         "raw_sum": r["raw_sum"]} for r in results],
            "not_weighed": sum(1 for e in edges if e["weight"] is None)}


def load_run(data: dict, path) -> dict:
    """A saved edges.json, refused when it was weighed over another output of Task A than `data`."""
    if not path.exists():
        sys.exit(f"{path} missing: run Task B first (python scripts/establish.py edges)")
    saved = json.loads(path.read_text(encoding="utf-8"))
    was, now = saved.get("run", {}).get("task_a"), data.get("run", {}).get("timestamp")
    if was != now:
        sys.exit(f"{path.name} was weighed over the Task A output of {was}, but {TYPES_JSON.name} is the output of {now}: run Task B again")
    return saved


def write_csv(path, tax: dict) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["child", "parent", "weight", "relative", "siblings", "depth", "root"])
        for e in tax["edges"]:
            w.writerow([e["child"], e["parent"], "" if e["weight"] is None else e["weight"],
                        "" if e["relative"] is None else e["relative"], e["siblings"], e["depth"], e["root"]])


def render_md(data: dict, tax: dict) -> str:
    by_id = {t["id"]: t for t in data["types"]}
    kids: dict[str, list[dict]] = {}
    for e in tax["edges"]:
        kids.setdefault(e["parent"], []).append(e)
    how = ("the likelihood that the statement \"One kind of 'Y' is 'X'\" is true, read at the token that writes true or false for "
           "it and averaged over the orders" if tax.get("mode") == "each" else
           "the likelihood of the statement \"One kind of 'Y' is 'X'\": the probability of the label of X as the next token after "
           "the sentence \"One kind of 'Y' is [\", among the types under the same parent and averaged over the orders. The weights "
           "of the types under one parent sum to 1")
    name = tax.get("name", TAXONOMY_NAME)
    lines = [f"# {name}", "",
             "Task B output: the weighted is-a edges between the types of Task A's output. Each type sits under its parent in the "
             f"taxonomy of that output. The number after a type is the weight of its edge: {how}. `-` marks an edge that was not "
             f"weighed. The root of the tree is \"{name}\". The {len(data['roots'])} root types sit directly under it, by edges "
             "that are not is-a statements and have no weight.", "", f"- {name}"]

    def walk(node: str, depth: int) -> None:
        for e in sorted(kids.get(node, []), key=lambda e: -(e["weight"] or 0)):
            w = "-" if e["weight"] is None else f"{e['weight']:.3f}"
            lines.append("  " * depth + f"- {by_id[e['child']].get('name', e['child'])} `{e['child']}` ({w})")
            walk(e["child"], depth + 1)

    for rid in data["roots"]:
        lines.append(f"  - {by_id[rid].get('name', rid)} `{rid}`")
        walk(rid, 2)
    return "\n".join(lines) + "\n"


def estimate_usd(data: dict, model: str, orders: int, per_question: int, only: list[str] | None, limit: int,
                 off_peak: bool | None, system: str | None = None, mode: str = "choice") -> float:
    """Rough cost in USD, 15% above the arithmetic. Every call reads the system message from the
    cache and pays for its own statements and an answer of a few tokens; two calls are counted at
    the uncached price, since the first requests cannot read a prefix that is not stored yet."""
    rate = deepseek.prices(model, off_peak)
    by_id = {t["id"]: t for t in data["types"]}
    shared = len(system if system is not None else context(data)) / PER_TOKEN
    calls = chars = answer = 0
    for q in plan(data, per_question, only, limit, mode):
        if not q["questions"]:
            continue
        for ids in groups(q["parent"], q["children"], 0, 0, per_question):
            calls += orders
            chars += orders * len(prompt_for(by_id[q["parent"]], ids, len(q["children"]), by_id, mode))
            answer += orders * (4 if mode == "choice" else 7 * len(ids) + 4)        # output tokens
    return 1.15 * (2 * shared * rate["input"] + calls * shared * rate["cache_read"] + answer * rate["output"]
                   + chars / PER_TOKEN * rate["input"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default="deepseek-v4-pro")
    ap.add_argument("--mode", choices=MODES, default="choice",
                    help="choice: the sentence \"One kind of 'Y' is [\" is completed with the label of one child type and an "
                         "edge's weight is the probability of its label as the next token, so the weights under one parent sum "
                         "to 1; each: every statement is marked true or false and an edge's weight is the probability of true")
    ap.add_argument("--orders", type=int, default=5, help="random orders of the list averaged per question")
    ap.add_argument("--per-question", type=int, default=18,
                    help="child types per question at most; in the choice form their labels must fit the 20 alternatives the "
                         "API returns per token")
    ap.add_argument("--workers", type=int, default=16, help="parent types weighed in parallel")
    ap.add_argument("--seed", type=int, default=0, help="seed of the statement orders and groups")
    ap.add_argument("--only", default="", metavar="ROOT,ROOT", help="root types to run")
    ap.add_argument("--limit", type=int, default=0, help="weigh only the first N parent types of each root type (smoke test)")
    ap.add_argument("--tag", default="", help="write edges.TAG.json and so on, leaving the untagged outputs alone")
    ap.add_argument("--off-peak", action="store_true", help="wait for DeepSeek's off-peak hours (half price) before the first call")
    ap.add_argument("--balance-wait", type=float, default=None, metavar="HOURS",
                    help="start only when the account balance covers the estimated cost; wait at most HOURS for a top-up (0: check once)")
    ap.add_argument("--dry-run", action="store_true", help="print the first question, the sizes and the estimated cost, without calling the API")
    ap.add_argument("--render", action="store_true",
                    help="write taxonomy_types.json, edges.md and edges.csv again from the saved edges.json, without calling the API")
    args = ap.parse_args()
    if not TYPES_JSON.exists():
        sys.exit(f"{TYPES_JSON} missing: run Task A first (python scripts/establish.py types)")
    if args.per_question < (2 if args.mode == "choice" else 1) or \
            args.per_question > (TOP_LOGPROBS - 1 if args.mode == "choice" else len(LABELS)):
        sys.exit(f"--per-question is out of range: in the choice form 2 to {TOP_LOGPROBS - 1}, since a share needs two types "
                 f"and the API returns {TOP_LOGPROBS} alternatives per token; otherwise 1 to {len(LABELS)}, the number of labels")
    data = json.loads(TYPES_JSON.read_text(encoding="utf-8"))
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    if bad := [r for r in only if r not in data["roots"]]:
        sys.exit(f"--only names no root type of Task A: {', '.join(bad)}")
    by_id = {t["id"]: t for t in data["types"]}
    orders = max(1, args.orders)
    if args.render:
        out = paths(args.tag)
        saved = load_run(data, out["json"])
        tax = taxonomy(data, saved["parents"], saved["run"].get("mode", "choice"))
        out["taxonomy"].write_text(json.dumps(tax, indent=2, ensure_ascii=False), encoding="utf-8")
        out["md"].write_text(render_md(data, tax), encoding="utf-8")
        write_csv(out["csv"], tax)
        print(f"rendered {len(tax['edges'])} edges of {out['json'].name} again, {tax['not_weighed']} without a weight")
        print("\n".join(f"-> {out[k]}" for k in ("taxonomy", "md", "csv")))
        return
    todo = plan(data, args.per_question, only, args.limit, args.mode)
    if not todo:
        sys.exit("no parent type to weigh")
    if args.dry_run:
        for rid in data["roots"]:
            qs = [q for q in todo if q["root"] == rid]
            if qs:
                print(f"[{rid}] {len(qs)} parent types down to depth {max(q['depth'] for q in qs)}, "
                      f"{sum(len(q['children']) for q in qs)} edges, {sum(q['questions'] for q in qs)} questions per order; "
                      f"most types under one parent: {max(len(q['children']) for q in qs)}", file=sys.stderr)
        q = next((q for q in todo if q["questions"]), todo[0])
        print(prompt_for(by_id[q["parent"]], groups(q["parent"], q["children"], 0, args.seed, args.per_question)[0],
                         len(q["children"]), by_id, args.mode))
        if args.mode == "choice":
            print(f"[start of the answer, sent as the prefix; the next token is read]\n{opening(by_id[q['parent']])}")
        system = context(data)
        calls = sum(q["questions"] for q in todo) * orders
        print(f"[dry run] system message: {len(system):,} characters (instructions, corpus, {len(catalogue_block(data)):,} characters of "
              f"Task A output), about {len(system) / PER_TOKEN / 1000:.0f}K tokens; {len(todo)} parent types, "
              f"{sum(len(q['children']) for q in todo):,} edges, {calls:,} calls with {orders} orders in the {args.mode!r} form; estimated cost "
              f"${estimate_usd(data, args.model, orders, args.per_question, only, args.limit, True, system, args.mode):.2f} off-peak, "
              f"${estimate_usd(data, args.model, orders, args.per_question, only, args.limit, False, system, args.mode):.2f} at peak; nothing was sent.",
              file=sys.stderr)
        return
    if args.balance_wait is not None:
        deepseek.wait_for_balance(estimate_usd(data, args.model, orders, args.per_question, only, args.limit,
                                               True if args.off_peak else None, mode=args.mode),
                                  args.balance_wait, f"Task B on {args.model}", model=args.model)
    waited = deepseek.off_peak_wait(3600) if args.off_peak else 0.0
    if waited:
        print(f"--off-peak: waiting {waited / 60:.0f} minutes for DeepSeek's off-peak hours", file=sys.stderr, flush=True)
        time.sleep(waited)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = paths(args.tag)
    t0 = time.time()
    results, usage = run_task_b(data, model=args.model, mode=args.mode, orders=orders, per_question=args.per_question,
                                workers=args.workers, seed=args.seed, only=only, limit=args.limit)
    tax = taxonomy(data, results, args.mode)
    prompt_tokens = usage["input_tokens"] + usage["cache_read_input_tokens"]
    meta = {"task": "B", "form": "is-a edges of Task A's taxonomy weighted by the token likelihood of \"One kind of 'Y' is 'X'\"; "
                                 "context = corpus + Task A output; one question per parent type",
            "provider": "deepseek", "model": args.model, "mode": args.mode, "parents_weighed": len(results),
            "edges_weighed": sum(1 for e in tax["edges"] if e["weight"] is not None), "orders": orders,
            "per_question": args.per_question, "top_logprobs": TOP_LOGPROBS, "seed": args.seed, "only": only, "limit": args.limit,
            "weight": tax["weights"], "seconds": round(time.time() - t0, 1),
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"), "usage": usage,
            "cache_read_share": round(usage["cache_read_input_tokens"] / prompt_tokens, 4) if prompt_tokens else None,
            "off_peak_wait_seconds": round(waited), "task_a": data.get("run", {}).get("timestamp")}
    out["json"].write_text(json.dumps({"run": meta, "parents": results}, indent=2, ensure_ascii=False), encoding="utf-8")
    out["taxonomy"].write_text(json.dumps(tax, indent=2, ensure_ascii=False), encoding="utf-8")
    out["md"].write_text(render_md(data, tax), encoding="utf-8")
    write_csv(out["csv"], tax)
    print(f"{len(results)} parent types weighed, {meta['edges_weighed']} edges with a weight, {tax['not_weighed']} without; "
          f"usage {usage}; {meta['cache_read_share']} of the prompt tokens read from cache; {meta['seconds']}s")
    print("\n".join(f"-> {p}" for p in out.values()))
    calls = sum(r["calls"] for r in results)
    if usage["failed_calls"] > max(5, 0.02 * calls):
        raise SystemExit(f"{usage['failed_calls']} of {calls} calls failed: the outputs were written but are incomplete")


if __name__ == "__main__":
    main()
