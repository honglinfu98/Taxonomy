"""Task B runner: is-a hierarchy over the Task A term types.

    python -m taxonomy.establishment.is_a [--provider deepseek|anthropic] [--orders 3] [--workers N]
        [--only asset,actor] [--limit N] [--out-dir DIR] [--dry-run] [--render-only]

For every term type X in runs/{run}/establishment/term_types.json, asks the model (cached corpus
plus the Task A catalogue as a second cached block) which term type in X's category X is-a, or
"none", and records a probability distribution over those parents.

Where the probabilities come from (--provider):
- deepseek (default): token probabilities. The options (the candidate parents and "none") are
  listed under one-character labels, and the model writes the label of its choice as the first
  value of its JSON answer, before any rationale (TASK_B_LOGPROB_PROMPT); it never states a
  probability. The API returns the top 20 alternatives of that token, so the probability of an
  option is the probability of its label at that position, renormalised over the labels
  (choice_probs). Each child is asked --orders times with the options in a different seeded
  random order and the distributions are averaged, which cancels any preference for a label or
  a position. As in the verbalised prompt, options below --min-p are dropped and at most --k
  entries (incl. none) are kept. A kept parent's rationale and citations are those the model
  wrote under "support" in the ordering that gave it the highest probability. Thinking is
  disabled. Each record also keeps the full averaged distribution (`token_distribution`) and,
  per ordering, the label map, the label written, the mass on alternatives that spell no label
  (`p_other`) and the mass outside the returned alternatives (`p_unseen`).
- anthropic: verbalised probabilities. Claude returns no log probabilities, so the model writes
  the distribution itself (TASK_B_PROMPT), one call per child; this reproduces the Haiku 5.5
  run of 2026-10-26.

Types and facets (prompts of 2026-12-21). A record of term_types.json is a facet: a question, the
type it divides (its parent type) and the types that answer it, stored under "values". Task B is
asked once per facet, because sibling types share their parent type: the options are the other
facets of the category, the choice is the facet that lists the parent type, and the answer names
that type under "parent_types". The weighted edges between facets are consolidated as before, so
every metric and every later stage keeps its meaning. taxonomy_dag.json also holds the taxonomy
at the level of types under "types": each type of a facet is-a the parent types named for the
facet's kept edges, and the types of a facet without a parent are kinds of the root type of their
category. A parent type that matches no type of the chosen facet is listed under "unplaced".

Writes is_a.json (all distributions, verified citations), is_a_edges.csv (child, parent,
probability) and is_a.md (per category, the consolidated DAG) to runs/{run}/establishment, or to
--out-dir.

Consolidation into a DAG. The "none" entry is removed and each child's weights are
renormalised over its candidate parents so they sum to exactly 1 (P(none) is kept as `p_none`
for reference). No probability threshold is applied: every weighted edge is kept, in
decreasing weight, unless it would close a cycle (a mutual pair resolves to the stronger
direction; an exact tie resolves by id order and is listed under "ties"). The first kept edge
is the primary parent, later ones are extra parents. --render-only redoes this step from the
saved is_a.json without calling the API.

Metrics (taxonomy/establishment/dag_metrics.py): information gain per node and per descent, AUC of the
reach-a-leaf curve, expected depth, leaves and effective leaves; computed overall, per
category, and (dag_metrics.json) for the sub-DAGs obtained by hiding edges below a display
weight 0..1, for Part 3 to optimise.

Outputs: is_a.json (distributions + dag), is_a_edges.csv (all weighted edges), is_a.md (tree
view + metrics), taxonomy_dag.json (nodes/edges/metrics, verified acyclic), is_a.dot,
dag_metrics.json (metrics across display weights).
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import math
import random
import re
import string
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from taxonomy import llm_deepseek as deepseek
from taxonomy.establishment.dag_metrics import dag_metrics, summary
from taxonomy.llm_context import build_request, client, load_corpus
from taxonomy.settings import OUTPUT, ROOT, RUN
from taxonomy.establishment.prompts import TASK_B_CATALOGUE_FOOTER, TASK_B_CATALOGUE_HEADER, TASK_B_NONE_OPTION, TASKS
from taxonomy.establishment.term_types import JSON_OUT as TERM_TYPES_JSON, parse_corpus, quote_found

OUT_DIR = OUTPUT / "establishment"
JSON_OUT = OUT_DIR / "is_a.json"
EDGES_OUT = OUT_DIR / "is_a_edges.csv"
MD_OUT = OUT_DIR / "is_a.md"
DAG_OUT = OUT_DIR / "taxonomy_dag.json"
DOT_OUT = OUT_DIR / "is_a.dot"
METRICS_OUT = OUT_DIR / "dag_metrics.json"
CATEGORIES = ["asset", "technology", "actor", "activity", "obligation_or_risk"]
PROVIDERS = {"deepseek": deepseek.DEFAULT_MODEL, "anthropic": "claude-haiku-5-5"}   # default model per provider
LABELS = string.ascii_uppercase + string.ascii_lowercase + string.digits          # one-character option labels
# Every DeepSeek answer is made to start with this text (chat prefix completion), so the label is
# the first generated token and always follows the same context. Left to itself the model varies
# the whitespace here, and the label distribution moves with it (by up to 0.09 in a test).
CHOICE_PREFIX = '{\n  "choice": "'


def _rel(p: Path) -> str:
    """Path relative to the repo root when it lies inside it (for text written into the outputs)."""
    try:
        return str(p.relative_to(ROOT))
    except ValueError:
        return str(p)


def set_out_dir(d: Path) -> None:
    """Point every output path at folder d (e.g. a smoke test that must not overwrite the main run)."""
    global OUT_DIR, JSON_OUT, EDGES_OUT, MD_OUT, DAG_OUT, DOT_OUT, METRICS_OUT
    OUT_DIR = d
    JSON_OUT, EDGES_OUT, MD_OUT = d / "is_a.json", d / "is_a_edges.csv", d / "is_a.md"
    DAG_OUT, DOT_OUT, METRICS_OUT = d / "taxonomy_dag.json", d / "is_a.dot", d / "dag_metrics.json"


def load_term_types() -> list[dict]:
    if not TERM_TYPES_JSON.exists():
        sys.exit(f"{TERM_TYPES_JSON} missing: run python -m taxonomy.establishment.term_types first")
    return json.loads(TERM_TYPES_JSON.read_text(encoding="utf-8"))["term_types"]


# Run v1 keeps the wording of its prompts in the blocks built here ("values"); every later run
# shows a record as a facet with its "types" and "parent_type", the words of the present prompts.
V1 = RUN == "v1"
ROOT_TYPE = {"asset": "crypto-asset", "technology": "DLT system", "actor": "actor", "activity": "activity",
             "obligation_or_risk": "obligation or risk"}


def parent_type(t: dict) -> str:
    """The type a facet divides, as Task A recorded it ("parent_type", or "asked_of" in the runs of 2026-12-21)."""
    return t.get("parent_type") or t.get("asked_of") or ""


def _head(t: dict) -> dict:
    """Identity and facet question of a record. The parent type is added only when Task A recorded
    it, so a catalogue made before that field existed gives the same prompt text as it did."""
    row = {"id": t["id"], "name": t["name"], "applies_to": t["applies_to"], "question": t["question"]}
    if parent_type(t):
        row["asked_of" if V1 else "parent_type"] = parent_type(t)
    return row


def _asked(t: dict) -> str:
    """The bracket appended to a candidate or option line when the record names its parent type."""
    return f' [{"asked of" if V1 else "parent type"}: {parent_type(t)}]' if parent_type(t) else ""


def catalogue_block(tts: list[dict]) -> str:
    """Compact catalogue of all records: the cached system block for Task B."""
    rows = [{**_head(t), "values" if V1 else "types": [v["value"] for v in t["values"]], "aliases": t.get("aliases", [])}
            for t in tts]
    return TASK_B_CATALOGUE_HEADER + json.dumps(rows, ensure_ascii=False, indent=0) + TASK_B_CATALOGUE_FOOTER


def child_text(t: dict) -> str:
    kids = ([{"value": v["value"], "definition": v["definition"]} for v in t["values"]] if V1 else
            [{"type": v["value"], "definition": v["definition"]} for v in t["values"]])
    return json.dumps({**_head(t), "description": t["description"], "aliases": t.get("aliases", []),
                       "values" if V1 else "types": kids}, ensure_ascii=False, indent=1)


def candidates_text(cands: list[dict]) -> str:
    return "\n".join(f'- {c["id"]}: {c["name"]} — {c["question"]}{_asked(c)}' for c in cands)


def parent_types(entry: dict) -> list[str]:
    """The types of the chosen facet that the child facet's types are kinds of, as the model wrote
    them (may be empty). "under_values" was the name of this field in the prompts of 2026-12-21."""
    uv = entry.get("parent_types") or entry.get("under_values")
    return [str(v).strip() for v in uv if str(v).strip()] if isinstance(uv, list) else []


def extract_json(text: str) -> dict:
    text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip())
    return json.loads(text[text.find("{"):text.rfind("}") + 1])


def normalise(dist: list[dict], allowed: set[str]) -> tuple[list[dict], float, list[str]]:
    """Drop unknown parents and the "none" entry, clamp negatives, merge duplicates, and
    renormalise over candidate parents to sum exactly 1. Returns (distribution, p_none, dropped).
    An entry keeps "parent_types" when the model named any."""
    merged: dict[str, dict] = {}
    dropped, p_none = [], 0.0
    for e in dist:
        pid = str(e.get("parent", "")).strip()
        p = max(float(e.get("probability", 0) or 0), 0.0)
        if pid == "none":
            p_none += p
            continue
        if pid not in allowed:
            dropped.append(pid)
            continue
        if pid in merged:
            merged[pid]["probability"] += p
        else:
            merged[pid] = {"parent": pid, "probability": p, "rationale": e.get("rationale", ""),
                           "citations": e.get("citations", []) or []}
            if parent_types(e):
                merged[pid]["parent_types"] = parent_types(e)
    total = sum(e["probability"] for e in merged.values())
    for e in merged.values():
        e["probability"] = round(e["probability"] / total, 4) if total > 0 else round(1 / len(merged), 4)
    out = sorted(merged.values(), key=lambda e: -e["probability"])
    if out:
        out[0]["probability"] = round(out[0]["probability"] + (1.0 - sum(e["probability"] for e in out)), 4)
    return out, round(p_none, 4), dropped


def verify_citations(dist: list[dict], docs) -> tuple[int, int]:
    n = ok = 0
    for e in dist:
        for c in e["citations"]:
            n += 1
            doc = docs.get(c.get("doc"), {})
            hit = c.get("section") in doc and quote_found(c.get("quote", ""), doc[c["section"]])
            if not hit:
                lab = next((l for l, txt in doc.items() if quote_found(c.get("quote", ""), txt)), None)
                if lab:
                    c["cited_section"], c["section"], hit = c.get("section"), lab, True
            c["verified"] = bool(hit)
            ok += hit
    return n, ok


def ask(cl, instructions: str, template: str, catalogue: str, child: dict, cands: list[dict],
        k: int, model: str, effort: str) -> dict:
    prompt = template.format(child=child_text(child), candidates=candidates_text(cands),
                             child_id=child["id"], k=k)
    req = build_request(instructions, prompt, model=model, max_tokens=4000, effort=effort,
                        extra_system=[catalogue], thinking={"type": "disabled"})
    msg = cl.messages.create(**req)
    text = "".join(b.text for b in msg.content if b.type == "text")
    u = msg.usage
    return {"text": text, "stop_reason": msg.stop_reason,
            "usage": {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                      "cache_creation_input_tokens": u.cache_creation_input_tokens,
                      "cache_read_input_tokens": u.cache_read_input_tokens}}


def _tok(t: dict) -> str:
    """Text of one logprobs token entry, from its UTF-8 bytes when the API gives them."""
    b = t.get("bytes")
    return bytes(b).decode("utf-8", "replace") if b else t.get("token", "")


def option_order(child: dict, cands: list[dict], order: int, seed: int = 0) -> list[str]:
    """The candidate ids and "none" in a seeded random order, one order per (seed, child, order)."""
    ids = [c["id"] for c in cands] + ["none"]
    random.Random(f"{seed}:{child['id']}:{order}").shuffle(ids)
    return ids


def options_text(ids: list[str], by_id: dict[str, dict]) -> str:
    lines = []
    for label, i in zip(LABELS, ids):
        if i == "none":
            lines.append(f"{label}. {TASK_B_NONE_OPTION}")
        else:
            c = by_id[i]
            lines.append(f'{label}. {c["id"]}: {c["name"]} — {c["question"]}{_asked(c)}')
    return "\n".join(lines)


def choice_probs(tokens: list[dict], labels: dict[str, str]) -> dict | None:
    """Probability of every option at the token that writes the value of "choice".

    `tokens` is the response's logprobs.content and `labels` maps label -> option id. The token
    holding the first character of the value is located in the decoded output. Each of its
    returned alternatives counts for option L when, after the part of the token that precedes the
    value (a merged opening quote, say), it spells L, optionally followed by the closing quote.
    Returns {"p": {option id: probability}, "sampled": option id written or None, "p_other": mass
    on alternatives that spell no label, "p_unseen": mass outside the returned alternatives}, or
    None when the output has no "choice" value."""
    text, spans = "", []
    for t in tokens:
        s = _tok(t)
        spans.append((len(text), len(text) + len(s)))
        text += s
    m = re.search(r'"choice"\s*:\s*"', text)
    if not m:
        return None
    pos = m.end()
    i = next((j for j, (a, b) in enumerate(spans) if a <= pos < b), None)
    if i is None:
        return None
    prefix = text[spans[i][0]:pos]

    def label_of(s: str) -> str | None:
        if not s.startswith(prefix):
            return None
        lab = s[len(prefix):].split('"', 1)[0].strip()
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
    return {"p": p, "sampled": labels[sampled] if sampled else None, "p_other": other,
            "p_unseen": max(0.0, 1.0 - seen)}


def ask_deepseek(system: str, template: str, child: dict, ids: list[str], by_id: dict[str, dict], k: int,
                 model: str, temperature: float, top_logprobs: int) -> dict:
    """One ordering of one child: the options in the order `ids`, scored by token probability."""
    labels = dict(zip(LABELS, ids))
    prompt = template.format(child=child_text(child), options=options_text(ids, by_id), k=k)
    resp = deepseek.chat([{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                         model=model, max_tokens=4000, temperature=temperature, logprobs=True,
                         top_logprobs=top_logprobs, assistant_prefix=CHOICE_PREFIX)
    ch = resp["choices"][0]
    u = resp.get("usage") or {}
    hit = u.get("prompt_cache_hit_tokens") or 0
    content = ch["message"].get("content") or ""
    text = content if content.startswith(CHOICE_PREFIX) else CHOICE_PREFIX + content
    tokens = ((ch.get("logprobs") or {}).get("content")) or []
    return {"text": text, "stop_reason": ch.get("finish_reason"), "labels": labels,
            "choice": choice_probs([{"token": CHOICE_PREFIX, "top_logprobs": []}, *tokens], labels),
            "usage": {"input_tokens": u.get("prompt_cache_miss_tokens", (u.get("prompt_tokens") or 0) - hit),
                      "output_tokens": u.get("completion_tokens") or 0,
                      "cache_creation_input_tokens": 0, "cache_read_input_tokens": hit}}


def combine_orders(child: dict, runs: list[dict], allowed: set[str], k: int, min_p: float) -> dict:
    """One child's record from its orderings: average the per-ordering option distributions (each
    renormalised over the labels), keep options with probability >= min_p, at most k incl. none,
    and attach to each kept parent a support entry: from an ordering whose written choice it was, if
    any (that rationale argues for it), else from the ordering that rated it highest."""
    dists, orders, support = [], [], {}
    for r in runs:
        c = r["choice"]
        info = {"labels": r["labels"], "stop_reason": r["stop_reason"]}
        d: dict[str, float] = {}
        if c and sum(c["p"].values()) > 0:
            tot = sum(c["p"].values())
            d = {o: q / tot for o, q in c["p"].items()}
            dists.append(d)
            info.update(sampled=c["sampled"], top=max(d, key=d.get), p_labels=round(tot, 6),
                        p_other=round(c["p_other"], 6), p_unseen=round(c["p_unseen"], 6),
                        p={o: round(q, 4) for o, q in sorted(d.items(), key=lambda x: -x[1]) if q >= 0.001})
        else:
            info["error"] = "no choice token in the output"
        try:
            for entry in extract_json(r["text"]).get("support") or []:
                o = r["labels"].get(str(entry.get("option", "")).strip())
                rank = (o == (c or {}).get("sampled"), d.get(o, 0.0))
                if o and o != "none" and (o not in support or rank > support[o][0]):
                    support[o] = (rank, entry)
        except (json.JSONDecodeError, ValueError, AttributeError) as e:
            info["support_error"] = f"unparseable: {e}"
        orders.append(info)
    full: dict[str, float] = {}
    for d in dists:
        for o, q in d.items():
            full[o] = full.get(o, 0.0) + q / len(dists)
    ranked = sorted(full.items(), key=lambda x: (-x[1], x[0]))
    kept = [(o, q) for o, q in ranked if q >= min_p][:k]
    entries = []
    for o, q in kept:
        if o == "none":
            continue
        s = support.get(o, (0.0, {}))[1]
        entries.append({"parent": o, "probability": q, "rationale": s.get("rationale", ""),
                        "parent_types": parent_types(s),
                        "citations": [c for c in (s.get("citations") or []) if isinstance(c, dict)]})
    dist, p_none, dropped = normalise(entries + [{"parent": "none", "probability": full.get("none", 0.0)}], allowed)
    return {"child": child["id"], "name": child["name"], "category": child["applies_to"], "distribution": dist,
            "p_none": p_none, "dropped_parents": dropped,
            "stop_reason": ",".join(sorted({str(r["stop_reason"]) for r in runs})),
            "token_distribution": {o: round(q, 6) for o, q in ranked}, "orders": orders}


def run_task_b(tts: list[dict], children: list[dict], docs, *, provider: str = "deepseek", model: str = "",
               effort: str = "high", k: int = 6, workers: int = 0, orders: int = 5, temperature: float = 1.0,
               top_logprobs: int = 20, min_p: float = 0.01, seed: int = 0) -> tuple[list[dict], dict, list[int]]:
    """Ask Task B for every child over the catalogue `tts`; return (results, usage, [citations, verified]).
    Shared with taxonomy.baselines.structure, so every catalogue gets the same hierarchy stage."""
    model = model or PROVIDERS[provider]
    by_id = {t["id"]: t for t in tts}
    catalogue = catalogue_block(tts)

    def cands(t: dict) -> list[dict]:
        return [c for c in tts if c["applies_to"] == t["applies_to"] and c["id"] != t["id"]]

    if provider == "anthropic":
        cl, n_orders = client(), 1
        instructions, template = TASKS["B"]

        def job(t: dict, o: int) -> dict:
            return ask(cl, instructions, template, catalogue, t, cands(t), k, model, effort)
    else:
        too_many = [t["id"] for t in children if len(cands(t)) + 1 > len(LABELS)]
        if too_many:
            raise SystemExit(f"{len(too_many)} children have more than {len(LABELS)} options (e.g. {too_many[0]}): "
                             "extend LABELS or split the category")
        if not 1 <= top_logprobs <= 20:
            raise SystemExit("--top-logprobs must be between 1 and 20 (the DeepSeek maximum)")
        instructions, template = TASKS["B-logprob"]
        system, n_orders = deepseek.system_text(instructions, [catalogue]), max(1, orders)

        def job(t: dict, o: int) -> dict:
            return ask_deepseek(system, template, t, option_order(t, cands(t), o, seed), by_id, k, model,
                                temperature, top_logprobs)

    jobs = [(t, o) for t in children for o in range(n_orders)]
    t0 = time.time()
    # Warm the prompt cache before fanning out, so the parallel calls read the system message at
    # the cached rate. Claude: one call writes the cache. DeepSeek stores a new prompt over time
    # (on 2026-12-21, 120K of 497K tokens were readable 10 seconds after the first request and all
    # of them four minutes later), so calls are sent one at a time, each followed by a pause of a
    # second per 5,000 tokens it paid for uncached, until a call reads 90% of its prompt from the
    # cache. If the fifth call still does not, the run stops: every parallel call would pay for
    # the whole system message.
    raw, n_warm, warm_limit = {}, 0, (5 if provider == "deepseek" else 1)
    while n_warm < min(len(jobs), warm_limit):
        r = raw[(jobs[n_warm][0]["id"], jobs[n_warm][1])] = job(*jobs[n_warm])
        n_warm += 1
        u = r["usage"]
        n_prompt = u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
        share = u["cache_read_input_tokens"] / n_prompt if n_prompt else 0.0
        print(f"warm-up {n_warm}: {u['input_tokens']:,} uncached input tokens, {u['cache_creation_input_tokens']:,} written to "
              f"cache, {u['cache_read_input_tokens']:,} read from cache ({share:.1%}; {time.time() - t0:.0f}s)", file=sys.stderr, flush=True)
        if provider != "deepseek":
            break
        time.sleep(max(5.0, u["input_tokens"] / 5000))
        if share >= 0.9:
            break
    else:
        if provider == "deepseek" and len(jobs) > warm_limit:
            raise SystemExit(f"after {warm_limit} calls in sequence the prompt is still not read from DeepSeek's cache; "
                             "stopped before the parallel calls")

    failed = []

    def safe(t: dict, o: int) -> dict:
        """One failed call (after the client's retries) must not discard the calls already paid for:
        it is recorded as an ordering without a choice, and the run fails at the end if too many did."""
        try:
            return job(t, o)
        except Exception as e:
            failed.append((t["id"], o))
            print(f"  FAILED {t['id']} (order {o + 1}): {type(e).__name__}: {str(e)[:200]}", file=sys.stderr, flush=True)
            return {"text": "", "stop_reason": f"error: {type(e).__name__}", "labels": {}, "choice": None,
                    "usage": dict.fromkeys(("input_tokens", "output_tokens", "cache_creation_input_tokens",
                                            "cache_read_input_tokens"), 0)}

    with ThreadPoolExecutor(max_workers=workers or (16 if provider == "deepseek" else 4)) as ex:
        futs = {ex.submit(safe, t, o): (t["id"], o) for t, o in jobs[n_warm:]}
        for i, f in enumerate(as_completed(futs), n_warm + 1):
            raw[futs[f]] = f.result()
            cid, o = futs[f]
            print(f"  {i}/{len(jobs)} {cid}" + (f" (order {o + 1})" if n_orders > 1 else ""), file=sys.stderr)

    results, n_cit = [], [0, 0]
    usage = dict.fromkeys(("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"), 0)
    for t in children:
        runs = [raw[(t["id"], o)] for o in range(n_orders)]
        for r in runs:
            for key in usage:
                usage[key] += r["usage"].get(key) or 0
        allowed = {c["id"] for c in cands(t)} | {"none"}
        if provider == "anthropic":
            r = runs[0]
            try:
                dist, p_none, dropped = normalise(extract_json(r["text"]).get("distribution", []), allowed)
            except (json.JSONDecodeError, ValueError) as e:
                dist, p_none, dropped = [], 0.0, [f"unparseable: {e}"]
            rec = {"child": t["id"], "name": t["name"], "category": t["applies_to"], "distribution": dist,
                   "p_none": p_none, "dropped_parents": dropped, "stop_reason": r["stop_reason"]}
        else:
            rec = combine_orders(t, runs, allowed, k, min_p)
        n, ok = verify_citations(rec["distribution"], docs)
        n_cit[0] += n
        n_cit[1] += ok
        results.append(rec)
    return results, usage, n_cit


def estimate_usd(tts: list[dict], children: list[dict], orders: int, model: str, off_peak: bool | None = None) -> float:
    """Estimated cost in USD of a DeepSeek run over `children`, 15% above the arithmetic. The first
    call pays for the system message (instructions, corpus, catalogue) uncached; every other call
    reads it from the cache and pays for its own question and an answer of about 800 tokens.
    Characters per token come from the Task A run when it recorded its prompt length, else 4.2,
    the ratio of the DeepSeek run of 2026-11-06."""
    system = deepseek.system_text(TASKS["B-logprob"][0], [catalogue_block(tts)])
    run = json.loads(TERM_TYPES_JSON.read_text(encoding="utf-8")).get("run", {}) if TERM_TYPES_JSON.exists() else {}
    per_token = len(deepseek.system_text(TASKS["A"][0])) / run["prompt_tokens"] if run.get("prompt_tokens") else 4.2
    by_cat: dict[str, int] = {}
    for t in tts:
        by_cat[t["applies_to"]] = by_cat.get(t["applies_to"], 0) + len(t["id"]) + len(t["name"]) + len(t["question"]) + len(_asked(t)) + 8
    question = sum(len(TASKS["B-logprob"][1]) + len(child_text(t)) + by_cat[t["applies_to"]] for t in children) / max(1, len(children))
    rate, calls = deepseek.prices(model, off_peak), len(children) * orders
    sys_tokens, q_tokens = len(system) / per_token, question / per_token
    return 1.15 * (sys_tokens * rate["input"]
                   + calls * (sys_tokens * rate["cache_read"] + q_tokens * rate["input"] + 800 * rate["output"]))


def logprob_summary(results: list[dict]) -> dict:
    """Run-level checks on the token probabilities: orderings without a readable choice, and the
    mean mass on alternatives that spell no label or fall outside the returned alternatives."""
    orders = [o for r in results for o in r.get("orders", [])]
    ok = [o for o in orders if "p_other" in o]

    def mean(xs: list[float]) -> float | None:
        return round(sum(xs) / len(xs), 4) if xs else None

    return {"orderings": len(orders), "orderings_without_choice": len(orders) - len(ok),
            "mean_p_other": mean([o["p_other"] for o in ok]), "mean_p_unseen": mean([o["p_unseen"] for o in ok]),
            "max_p_unseen": max((o["p_unseen"] for o in ok), default=None),
            "written_choice_was_most_probable": mean([float(o["sampled"] == o["top"]) for o in ok])}


def consolidate(results: list[dict]) -> dict:
    """Greedy acyclic selection over every weighted edge.
    Returns {"nodes": {child: {"parents": [(parent, p), ...], "p_none": float}}, "ties": [...],
             "dropped_for_cycle": [[child, parent, p], ...]}; an empty parents list means root."""
    p_none = {r["child"]: r.get("p_none", 0.0) for r in results}
    P = {(r["child"], e["parent"]): e["probability"] for r in results for e in r["distribution"]}
    parents: dict[str, list[tuple[str, float]]] = {r["child"]: [] for r in results}
    dropped: list[list] = []

    def reaches(src: str, dst: str) -> bool:        # is dst an ancestor-or-self of src?
        stack, seen = [src], set()
        while stack:
            n = stack.pop()
            if n == dst:
                return True
            if n not in seen:
                seen.add(n)
                stack.extend(pp for pp, _ in parents.get(n, []))
        return False

    for p, (child, parent) in sorted(((p, k) for k, p in P.items()), reverse=True):
        if p <= 0:
            continue
        if reaches(parent, child):                   # parent already descends from child -> cycle
            dropped.append([child, parent, p])
            continue
        parents[child].append((parent, p))

    ties = [[c, q, p] for c, ps in parents.items() for q, p in ps
            if P.get((q, c)) is not None and abs(P[(q, c)] - p) < 1e-9]

    indeg = {c: len(ps) for c, ps in parents.items()}
    kids: dict[str, list[str]] = {}
    for c, ps in parents.items():
        for q, _ in ps:
            kids.setdefault(q, []).append(c)
            indeg.setdefault(q, 0)            # a parent outside a partial run (--only/--limit) has no recorded parents
    order, queue = [], [c for c, d in indeg.items() if d == 0]
    while queue:
        n = queue.pop()
        order.append(n)
        for k in kids.get(n, []):
            indeg[k] -= 1
            if indeg[k] == 0:
                queue.append(k)
    assert len(order) == len(indeg), "consolidated graph is not acyclic"
    return {"nodes": {c: {"parents": ps, "p_none": p_none[c]} for c, ps in parents.items()},
            "ties": ties, "dropped_for_cycle": dropped}


def prune(dag: dict, min_w: float) -> dict:
    """Sub-DAG keeping only edges with weight >= min_w (a display/what-if filter, not a rule)."""
    return {"nodes": {c: {"parents": [(q, p) for q, p in n["parents"] if p >= min_w - 1e-12], "p_none": n["p_none"]}
                      for c, n in dag["nodes"].items()}, "ties": dag["ties"], "dropped_for_cycle": dag["dropped_for_cycle"]}


def all_metrics(results: list[dict], dag: dict) -> dict:
    parents = {c: n["parents"] for c, n in dag["nodes"].items()}
    cats = {r["child"]: r["category"] for r in results}
    return {"overall": dag_metrics(parents),
            "by_category": {cat: dag_metrics(parents, [c for c in parents if cats[c] == cat]) for cat in CATEGORIES
                            if any(cats[c] == cat for c in parents)}}


def metrics_spectrum(results: list[dict], dag: dict, step: float = 0.01) -> list[dict]:
    out = []
    n = int(round(1 / step))
    for i in range(n + 1):
        thr = round(i * step, 4)
        m = all_metrics(results, prune(dag, thr))
        out.append({"min_weight": thr, **summary(m["overall"]),
                    "by_category": {cat: summary(v) for cat, v in m["by_category"].items()}})
    return out


def _metric_line(m: dict) -> str:
    return (f"{m['nodes']} nodes, {m['edges']} is-a edges, {m['roots']} roots, {m['leaves']} leaves, max depth {m['max_depth']}; "
            f"information gain {m['information_gain']['total_bits']:.2f} bits total, {m['information_gain']['bits_per_descent']:.2f} bits per descent; "
            f"AUC {m['auc']['value']:.3f}, expected depth {m['auc']['expected_depth']:.2f}; "
            f"effective leaves {m['leaves_needed']['effective_leaves']:.1f}, {m['leaves_needed']['leaves_for_90pct']} leaves hold 90% of descents.")


def render_md(results: list[dict], by_id: dict[str, dict], dag: dict, metrics: dict) -> str:
    nodes = dag["nodes"]
    lines = ["# Task B output: is-a DAG of term types", "",
             "Each child's weights over its candidate parents sum to 1 (the model's `none` entry is removed and recorded as "
             "P(none)). Every weighted edge is kept unless it would close a cycle; edges are taken greedily by weight, so a "
             "mutual pair resolves to the stronger direction. The first kept parent is the tree position; further parents "
             f"appear as *also under*. Roots have no kept parent. Full distributions: `{_rel(JSON_OUT)}`; DAG as "
             f"nodes/edges/metrics: `{_rel(DAG_OUT)}`, `{_rel(DOT_OUT)}`; metrics when hiding edges below a weight: "
             f"`{_rel(METRICS_OUT)}`.", "",
             "**Overall.** " + _metric_line(metrics["overall"]),
             f"Edges dropped to keep the graph acyclic: {len(dag['dropped_for_cycle'])}.", ""]
    if dag["ties"]:
        lines += ["Exact ties resolved by id order (review): " + "; ".join(f"`{c}` is-a `{q}` ({p:.2f}, reverse equal)" for c, q, p in dag["ties"]), ""]
    for cat in CATEGORIES:
        ids = [r["child"] for r in results if r["category"] == cat]
        if not ids:
            continue
        children: dict[str, list[str]] = {}
        for c in ids:
            prim = nodes[c]["parents"][0][0] if nodes[c]["parents"] else "none"
            children.setdefault(prim, []).append(c)
        lines += [f"## {cat}", "", _metric_line(metrics["by_category"][cat]), ""]
        ig = metrics["by_category"][cat]["information_gain"]["per_node"]

        def walk(node: str, depth: int) -> None:
            kids = children.get(node, [])
            kids.sort(key=lambda x: -(nodes[x]["parents"][0][1] if nodes[x]["parents"] else nodes[x]["p_none"]))
            for c in kids:
                ps = nodes[c]["parents"]
                tag = f"  (w={ps[0][1]:.2f})" if ps else "  (root)"
                also = "; also under " + ", ".join(f"`{q}` (p={pq:.2f})" for q, pq in ps[1:]) if len(ps) > 1 else ""
                bits = f"; IG {ig[c]:.2f} bits" if c in ig else ""
                lines.append("  " * depth + f"- {by_id[c]['name']} `{c}`{tag}{also}{bits}")
                walk(c, depth + 1)

        walk("none", 0)
        lines.append("")
    return "\n".join(lines)


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")


def type_taxonomy(by_id: dict[str, dict], dag: dict, named: dict[tuple[str, str], list[str]]) -> dict:
    """The taxonomy at the level of types: nodes are the types of every facet and the root type of
    each category, and an edge says that the child type is-a the parent type.

    `named` maps a kept facet edge (child facet, parent facet) to the parent types Task B wrote.
    Each is matched to a type of the parent facet by its name (case and punctuation aside, then by
    string similarity at 0.85); every type of the child facet then goes under each matched type
    with the weight of the facet edge. A facet without a kept parent has its types under the root
    type of its category. A kept edge with no parent type named or matched is listed in
    "unplaced", and the types of a facet all of whose edges are unplaced hang under the root type."""
    def tid(facet: str, name: str) -> str:
        return f"{facet}/{_slug(name)}"

    nodes = [{"id": f"root/{cat}", "name": ROOT_TYPE[cat], "category": cat, "root": True} for cat in CATEGORIES
             if any(by_id[c]["applies_to"] == cat for c in dag["nodes"])]
    edges, unplaced = [], []
    for c, node in dag["nodes"].items():
        t = by_id[c]
        kids = [tid(c, v["value"]) for v in t["values"]]
        nodes += [{"id": k, "name": v["value"], "category": t["applies_to"], "facet": c, "question": t["question"],
                   "definition": v.get("definition", "")} for k, v in zip(kids, t["values"])]
        placed = False
        for q, p in node["parents"]:
            labels = {_slug(v["value"]): v["value"] for v in by_id[q]["values"]}
            hits = []
            for name in named.get((c, q), []):
                key = _slug(name)
                if key not in labels:
                    close = difflib.get_close_matches(key, list(labels), n=1, cutoff=0.85)
                    key = close[0] if close else None
                if key and tid(q, labels[key]) not in hits:
                    hits.append(tid(q, labels[key]))
            if not hits:
                unplaced.append({"facet": c, "parent_facet": q, "probability": p, "named": named.get((c, q), [])})
                continue
            placed = True
            edges += [{"child": k, "parent": h, "probability": p, "facet": c} for k in kids for h in hits]
        if not placed:
            edges += [{"child": k, "parent": f"root/{t['applies_to']}", "probability": 1.0, "facet": c} for k in kids]
    return {"relation": "is-a", "nodes": nodes, "edges": edges, "unplaced": unplaced}


def export_dag(results: list[dict], by_id: dict[str, dict], dag: dict, metrics: dict) -> None:
    nodes = dag["nodes"]
    # the types of the parent facet that the child facet's types are kinds of, where Task B named them
    named = {(r["child"], e["parent"]): parent_types(e) for r in results for e in r["distribution"] if parent_types(e)}
    out = {"relation": "is-a", "threshold": None,
           "nodes": [{"id": c, "name": by_id[c]["name"], "category": by_id[c]["applies_to"],
                      "question": by_id[c]["question"], "root": not nodes[c]["parents"], "p_none": nodes[c]["p_none"]}
                     for c in nodes],
           "edges": [{"child": c, "parent": q, "probability": p,
                      **({"parent_types": named[(c, q)]} if (c, q) in named else {})}
                     for c in nodes for q, p in nodes[c]["parents"]],
           "ties": dag["ties"], "dropped_for_cycle": dag["dropped_for_cycle"], "metrics": metrics}
    if not V1:                       # run v1 keeps the file it was published with
        out["types"] = type_taxonomy(by_id, dag, named)
    DAG_OUT.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    dot = ["digraph is_a {", "  rankdir=BT; node [shape=box, fontsize=10];"]
    for cat in CATEGORIES:
        ids = [c for c in nodes if by_id[c]["applies_to"] == cat]
        if ids:
            dot.append(f'  subgraph "cluster_{cat}" {{ label="{cat}";')
            dot += [f'    "{c}" [label="{by_id[c]["name"].replace(chr(34), "")}"];' for c in ids]
            dot.append("  }")
    dot += [f'  "{c}" -> "{q}" [label="{p:.2f}"];' for c in nodes for q, p in nodes[c]["parents"]]
    dot.append("}")
    DOT_OUT.write_text("\n".join(dot), encoding="utf-8")


def dry_run(tts: list[dict], child: dict, provider: str, model: str, k: int, seed: int) -> None:
    """Print the user message the first call would send, and what precedes it; send nothing."""
    by_id = {t["id"]: t for t in tts}
    cands = [c for c in tts if c["applies_to"] == child["applies_to"] and c["id"] != child["id"]]
    if provider == "anthropic":
        prompt = TASKS["B"][1].format(child=child_text(child), candidates=candidates_text(cands), child_id=child["id"], k=k)
    else:
        prompt = TASKS["B-logprob"][1].format(child=child_text(child), options=options_text(option_order(child, cands, 0, seed), by_id), k=k)
    print(prompt)
    print(f"[dry run] {provider} / {model}: the system message holds the instructions, the corpus "
          f"({len(load_corpus()):,} characters) and the catalogue ({len(catalogue_block(tts)):,} characters); "
          f"{len(cands) + 1} options for {child['id']}; nothing was sent.", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--provider", default="deepseek", choices=sorted(PROVIDERS),
                    help="deepseek: token probabilities (default); anthropic: probabilities written by the model")
    ap.add_argument("--model", default="", help="default: deepseek-flash (deepseek) or claude-haiku-5-5 (anthropic)")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high"],
                    help="anthropic only; DeepSeek runs with thinking disabled")
    ap.add_argument("--k", type=int, default=6, help="max entries in each distribution, incl. none")
    ap.add_argument("--orders", type=int, default=5,
                    help="deepseek: random option orders averaged per child (repeats of one request vary by ~0.1)")
    ap.add_argument("--min-p", type=float, default=0.01, help="deepseek: drop options below this probability")
    ap.add_argument("--temperature", type=float, default=1.0,
                    help="deepseek: sampling temperature; 1.0 leaves the model's distribution unscaled")
    ap.add_argument("--top-logprobs", type=int, default=20, help="deepseek: alternatives returned per token (maximum 20)")
    ap.add_argument("--seed", type=int, default=0, help="deepseek: seed of the option orders")
    ap.add_argument("--workers", type=int, default=0, help="parallel requests (default 4 for anthropic, 16 for deepseek)")
    ap.add_argument("--balance-wait", type=float, default=None, metavar="HOURS",
                    help="deepseek: before the first call compare the account balance with the estimated cost of the run; "
                         "while it is short, check again every 5 minutes for at most HOURS hours, then exit with status 4 "
                         "(0: check once). Default: no check")
    ap.add_argument("--off-peak", action="store_true",
                    help="deepseek: before the first call, wait for an off-peak period of at least an hour (half price; "
                         "peak is 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday)")
    ap.add_argument("--only", default="", help="comma-separated categories to run")
    ap.add_argument("--limit", type=int, default=0, help="run only the first N children (smoke test)")
    ap.add_argument("--out-dir", default="", help="write here instead of runs/<run>/establishment; --render-only reads from it")
    ap.add_argument("--dry-run", action="store_true", help="print the first prompt and stop, without calling the API")
    ap.add_argument("--render-only", action="store_true", help="rebuild the DAG and is_a.md from saved is_a.json")
    args = ap.parse_args()
    if args.out_dir:
        set_out_dir(Path(args.out_dir).resolve())

    tts = load_term_types()
    by_id = {t["id"]: t for t in tts}
    if args.render_only:
        saved = json.loads(JSON_OUT.read_text(encoding="utf-8"))
        results = saved["is_a"]
        for r in results:                      # saved by an older run? strip "none" and renormalise over parents
            allowed = {t["id"] for t in tts if t["applies_to"] == r["category"] and t["id"] != r["child"]}
            dist, p_none, _ = normalise(r["distribution"], allowed)
            r["distribution"], r["p_none"] = dist, r.get("p_none", p_none)
        finish(results, by_id, saved)
        return
    model = args.model or PROVIDERS[args.provider]
    cats = [c for c in args.only.split(",") if c] or CATEGORIES
    children = [t for t in tts if t["applies_to"] in cats][: args.limit or None]
    if args.dry_run:
        dry_run(tts, children[0], args.provider, model, args.k, args.seed)
        return
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    docs = parse_corpus(load_corpus())
    deep = args.provider == "deepseek"
    waited = 0.0
    if deep and args.balance_wait is not None:
        need = estimate_usd(tts, children, max(1, args.orders), model, off_peak=True if args.off_peak else None)
        deepseek.wait_for_balance(need, args.balance_wait, f"this run ({len(children)} types x {max(1, args.orders)} orders on {model})")
    if deep and args.off_peak:
        waited = deepseek.off_peak_wait(3600)
        if waited:
            print(f"--off-peak: waiting {waited / 60:.0f} minutes for DeepSeek's off-peak hours", file=sys.stderr, flush=True)
            time.sleep(waited)
    t0 = time.time()
    results, usage, n_cit = run_task_b(tts, children, docs, provider=args.provider, model=model, effort=args.effort,
                                       k=args.k, workers=args.workers, orders=args.orders, temperature=args.temperature,
                                       top_logprobs=args.top_logprobs, min_p=args.min_p, seed=args.seed)
    calls = len(children) * (max(1, args.orders) if deep else 1)
    prompt_tokens = usage["input_tokens"] + usage["cache_creation_input_tokens"] + usage["cache_read_input_tokens"]
    n_failed = sum(str(o.get("stop_reason", "")).startswith("error") for r in results for o in r.get("orders", [r]))
    meta = {"task": "B", "provider": args.provider, "model": model,
            "effort": "none (thinking disabled)" if deep else args.effort, "k": args.k, "children": len(children),
            "calls": calls, "failed_calls": n_failed,
            "seconds": round(time.time() - t0, 1), "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "usage": usage, "cache_read_share": round(usage["cache_read_input_tokens"] / prompt_tokens, 4) if prompt_tokens else None,
            "citations": n_cit[0], "citations_verified": n_cit[1]}
    if deep:
        meta.update({"probability": "token probability of the option label written as the choice, averaged over orderings",
                     "orders": max(1, args.orders), "min_p": args.min_p, "temperature": args.temperature,
                     "top_logprobs": args.top_logprobs, "seed": args.seed, "off_peak_wait_seconds": round(waited),
                     "checks": logprob_summary(results)})
    finish(results, by_id, {"run": meta, "is_a": results})
    print(f"citations {n_cit[1]}/{n_cit[0]} verified; usage {usage}; "
          f"{meta['cache_read_share']} of the prompt tokens read from cache; {meta['seconds']}s")
    if deep:
        print(f"token-probability checks: {meta['checks']}")
    if n_failed > max(5, 0.02 * calls):
        raise SystemExit(f"{n_failed} of {calls} calls failed: the outputs were written but are incomplete")
    if n_failed:
        print(f"WARNING: {n_failed} of {calls} calls failed and count as orderings without a choice", file=sys.stderr)


def finish(results: list[dict], by_id: dict[str, dict], saved: dict) -> None:
    """Consolidate, measure, and write every output file."""
    dag = consolidate(results)
    metrics = all_metrics(results, dag)
    saved["dag"] = {"threshold": None, **dag}
    JSON_OUT.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")
    with EDGES_OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["child", "parent", "weight", "category", "kept_in_dag"])
        kept = {(c, q) for c, n in dag["nodes"].items() for q, _ in n["parents"]}
        for r in results:
            for e in r["distribution"]:
                w.writerow([r["child"], e["parent"], e["probability"], r["category"], (r["child"], e["parent"]) in kept])
    MD_OUT.write_text(render_md(results, by_id, dag, metrics), encoding="utf-8")
    export_dag(results, by_id, dag, metrics)
    METRICS_OUT.write_text(json.dumps({"step": 0.01, "note": "metrics of the sub-DAG keeping edges with weight >= min_weight",
                                       "spectrum": metrics_spectrum(results, dag)}, indent=1), encoding="utf-8")
    print_dag(results, dag, metrics)
    print(f"-> {JSON_OUT}\n-> {EDGES_OUT}\n-> {MD_OUT}\n-> {DAG_OUT}\n-> {DOT_OUT}\n-> {METRICS_OUT}")


def print_dag(results: list[dict], dag: dict, metrics: dict) -> None:
    nodes = dag["nodes"]
    for r in results:
        ps = nodes[r["child"]]["parents"]
        head = f"{ps[0][0][:36]:36} w={ps[0][1]:.2f}" if ps else f"{'ROOT':36} (P(none) was {nodes[r['child']]['p_none']:.2f})"
        extra = f"  +{len(ps) - 1} more parent(s)" if len(ps) > 1 else ""
        print(f"{r['child'][:38]:38} is-a {head}{extra}")
    sums = [round(sum(e["probability"] for e in r["distribution"]), 4) for r in results]
    m = metrics["overall"]
    print(f"\nacyclic: yes; every distribution sums to 1: {all(x == 1.0 for x in sums)}; ties: {len(dag['ties'])}; "
          f"edges dropped for cycles: {len(dag['dropped_for_cycle'])}")
    print("overall: " + _metric_line(m))
    for cat, v in metrics["by_category"].items():
        print(f"  {cat:18} " + _metric_line(v))


if __name__ == "__main__":
    main()
