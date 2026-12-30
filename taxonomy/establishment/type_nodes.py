"""Task A runner: the types of the corpus (the nodes of the taxonomy), root types included.

    python -m taxonomy.establishment.type_nodes [--model claude-fable-5-2] [--roots-effort high] [--effort medium]
        [--max-tokens 128000] [--workers 3] [--rounds 3] [--only root_a,root_b] [--roots-only] [--verify-only]

Task A writes nodes only; the is-a edges are Task B (type_edges.py). It runs in two steps over
one cached context (instructions and corpus behind a 1-hour cache breakpoint):

  step 1   one call: the root types, each with its record and an inventory of the working names
           of the types under it. The number of root types is open.
  step 2   one call per root type, `--workers` at a time: a record for every grounded type that
           is a kind of that root type. An answer cut off at the output limit is followed by
           another call that lists the ids already written and asks for the rest, at most
           `--rounds` calls per root type.

Step 1 runs alone, so that it writes the cache and so that a refusal or an answer without root
types stops the run before step 2 is paid for. Every answer is written to disk as it arrives
(types.raw.roots.txt, types.raw.<root>.<round>.txt), and a connection that ends before the
model has finished is asked once more. A step-2 request that the API refuses (a usage limit,
for instance) stops the run: no further root type is asked, the saved answers stay, types.json
is not written, and the message lists the root types to finish with `--only`. `--only` asks step 2 again for the named root types and
reuses the saved answers of step 1 and of the other root types; `--verify-only` rebuilds the
outputs from the saved answers without calling the API.

Outputs in runs/{run}/establishment/:
  types.json               run metadata, the root type ids, every type (root types first, each
                           with "root" and "is_root"), the step-1 inventory and the notes
  types.verification.json  the citation check: the cited document and section exist and the
                           quote occurs in that section (as in term_types.py)

Thinking cannot be switched off on Fable and counts in max_tokens (128,000 at most). The
per-category run of 2026-12-21 at effort high spent 39K to 68K tokens of each call on thinking
and one call hit the limit, so step 2 defaults to effort medium and step 1 to high.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from taxonomy.establishment.prompts import (TASK_A_ROOTS_PROMPT, TASK_A_TYPES_CONTINUE, TASK_A_TYPES_PROMPT,
                                            TYPE_INSTRUCTIONS, with_manifest)
from taxonomy.establishment.term_types import CLAUDE_CONTEXT, NO_DISABLE, USAGE_KEYS, manifest, parse_corpus, quote_found
from taxonomy.llm_context import build_request, client, load_corpus
from taxonomy.settings import OUTPUT

OUT_DIR = OUTPUT / "establishment"
JSON_OUT = OUT_DIR / "types.json"
VERIFY_OUT = OUT_DIR / "types.verification.json"
ABNORMAL = ("stream_error",)


def raw_file(name: str, round_: int | None = None):
    """Where one answer is written: types.raw.roots.txt, or types.raw.<root>.<round>.txt."""
    return OUT_DIR / (f"types.raw.{name}.txt" if round_ is None else f"types.raw.{name}.{round_}.txt")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")


def records(text: str, key: str) -> dict:
    """Parse an answer whose records are the list under `key`. A valid JSON object is returned as
    it is. Otherwise the records are read one by one: a record that does not parse is skipped and
    reading resumes at the next one (a nested object never has an "id" key), and a failure with no
    record after it is the cut-off end of a truncated answer. Returns {key: [...], "truncated",
    "skipped", plus the other keys of a valid answer}."""
    body = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip())
    start, end = body.find("{"), body.rfind("}")
    if start >= 0 and end > start:
        try:
            d = json.loads(body[start:end + 1])
            if isinstance(d, dict) and isinstance(d.get(key), list):
                return {**d, "truncated": False, "skipped": 0}
        except json.JSONDecodeError:
            pass
    m = re.search(r'"%s"\s*:\s*\[' % re.escape(key), body)
    if not m:
        return {key: [], "truncated": True, "skipped": 0}
    dec, pos, items, skipped, truncated = json.JSONDecoder(), m.end(), [], 0, False
    nxt = re.compile(r'\{\s*"id"\s*:')
    while True:
        pos = re.compile(r"\s*,?\s*").match(body, pos).end()
        if pos >= len(body) or body[pos] != "{":
            truncated = pos >= len(body)
            break
        try:
            obj, pos = dec.raw_decode(body, pos)
        except json.JSONDecodeError:
            n = nxt.search(body, pos + 1)
            if n is None:
                truncated = True
                break
            skipped, pos = skipped + 1, n.start()
            continue
        items.append(obj)
    return {key: items, "truncated": truncated, "skipped": skipped}


def verify(types: list[dict], docs: dict[int, dict[str, str]]) -> dict:
    """Check every citation in place (c["verified"]); a quote found under another label of the
    cited document is relabelled and counts as verified, as in term_types.verify."""
    checks = []
    for t in types:
        for c in t.get("citations") or []:
            if not isinstance(c, dict):
                continue
            doc, quote = docs.get(c.get("doc")), c.get("quote", "")
            if doc is None:
                status = "no_such_document"
            elif c.get("section") in doc and quote_found(quote, doc[c["section"]]):
                status = "ok"
            else:
                hit = next((lab for lab, txt in doc.items() if quote_found(quote, txt)), None)
                if hit is not None:
                    c["cited_section"], c["section"], status = c.get("section"), hit, "relabelled"
                else:
                    status = "no_such_section" if c.get("section") not in doc else "quote_not_found"
            c["verified"] = status in ("ok", "relabelled")
            checks.append({"type": t.get("id"), "status": status, **c})
    n, ok = len(checks), sum(c["verified"] for c in checks)
    return {"citations": n, "verified": ok, "exact": sum(c["status"] == "ok" for c in checks),
            "relabelled": sum(c["status"] == "relabelled" for c in checks),
            "rejection_rate": round(1 - ok / n, 4) if n else None,
            "types_without_verified_citation": [t.get("id") for t in types
                                                if not any(c.get("verified") for c in t.get("citations") or [] if isinstance(c, dict))],
            "rejected": [c for c in checks if not c["verified"]]}


def ask(cl, req: dict, raw, label: str) -> dict:
    """One streamed call, written to `raw` as it arrives; a connection that ends before the
    answer is complete is asked once more. Returns text, stop_reason, usage, seconds, error."""
    def once() -> dict:
        t0, parts, n, last = time.time(), [], 0, time.time()
        try:
            # The file is opened once the request has been accepted, so a request that is refused
            # (a usage limit, a rejected key) leaves an answer saved by an earlier run in place.
            with cl.messages.stream(**req) as stream, raw.open("w", encoding="utf-8") as f:
                for piece in stream.text_stream:
                    f.write(piece)
                    parts.append(piece)
                    n += len(piece)
                    if time.time() - last >= 60:
                        f.flush()
                        print(f"  {label}: {n:,} characters received ({time.time() - t0:.0f}s)", file=sys.stderr, flush=True)
                        last = time.time()
                msg = stream.get_final_message()
        except Exception as e:
            if not parts:
                raise                                        # nothing arrived: an error of the request itself
            return {"text": "".join(parts), "stop_reason": "stream_error", "usage": dict.fromkeys(USAGE_KEYS, 0),
                    "served_model": None, "seconds": round(time.time() - t0, 1), "error": f"{type(e).__name__}: {str(e)[:200]}"}
        u = {k: getattr(msg.usage, k, 0) or 0 for k in USAGE_KEYS}
        return {"text": "".join(parts), "stop_reason": msg.stop_reason, "usage": u, "served_model": msg.model,
                "seconds": round(time.time() - t0, 1), "error": None}

    res = once()
    if res["stop_reason"] in ABNORMAL:
        print(f"{label}: the connection ended before the answer was complete ({res['error']}); asking once more", file=sys.stderr, flush=True)
        first, res = res, once()
        res["usage"] = {k: res["usage"][k] + first["usage"][k] for k in USAGE_KEYS}
        res["retried_after"] = first["error"]
    u = res["usage"]
    n_prompt = u["input_tokens"] + u["cache_creation_input_tokens"] + u["cache_read_input_tokens"]
    print(f"{label}: stop_reason {res['stop_reason']}; prompt {n_prompt:,} tokens, "
          f"{u['cache_read_input_tokens'] / n_prompt if n_prompt else 0:.1%} read from cache, {u['cache_creation_input_tokens']:,} "
          f"written to cache; {u['output_tokens']:,} output tokens; {res['seconds']:.0f}s", file=sys.stderr, flush=True)
    return res


def roots_text(roots: list[dict]) -> str:
    return "\n".join(f'- {r["id"]}: {r.get("name", "")}. {r.get("definition", "")}' for r in roots)


def clean_roots(found: list) -> list[dict]:
    """Root records with usable, unique ids."""
    out, seen = [], set()
    for r in found:
        if not isinstance(r, dict) or not (r.get("id") or r.get("name")):
            continue
        r["id"] = slug(r.get("id") or r["name"])
        base, k = r["id"], 2
        while r["id"] in seen:
            r["id"], k = f"{base}_{k}", k + 1
        seen.add(r["id"])
        out.append(r)
    return out


def run(model: str, roots_effort: str, effort: str, max_tokens: int, workers: int, rounds: int,
        only: list[str] | None = None, roots_only: bool = False, offline: bool = False,
        *, output_dir=OUT_DIR, transport=None) -> tuple[dict, dict]:
    """Both steps: (result, run metadata). `offline` reads every answer from the saved files."""
    json_out = output_dir / "types.json"
    send = transport or ask
    output_dir.mkdir(parents=True, exist_ok=True)
    corpus = load_corpus()
    listing = manifest(corpus, parse_corpus(corpus))
    extra = {} if model.startswith(NO_DISABLE) else {"thinking": {"type": "adaptive"}}
    cl, limit, calls, t0 = (None if offline or transport else client()), max_tokens, [], time.time()

    def request(user: str, eff: str) -> dict:
        return build_request(TYPE_INSTRUCTIONS, with_manifest(user, listing), model=model, max_tokens=limit, effort=eff, **extra)

    if not offline and not transport:
        try:                                             # exact prompt length: free, and it sets the room left for an answer
            req = request(TASK_A_ROOTS_PROMPT, roots_effort)
            n_in = cl.messages.count_tokens(model=model, system=req["system"], messages=req["messages"]).input_tokens
            limit = min(limit, CLAUDE_CONTEXT - n_in - 4000)           # step 2 adds the root list and an inventory
            print(f"prompt: {n_in:,} tokens on {model}; max_tokens {limit:,} per call", file=sys.stderr, flush=True)
        except Exception as e:
            print(f"prompt length not counted ({type(e).__name__}: {str(e)[:120]})", file=sys.stderr, flush=True)
        if limit < 2000:
            raise SystemExit(f"the prompt leaves no room for an answer in the {CLAUDE_CONTEXT:,}-token context")

    # ---- step 1: root types and inventory
    f = output_dir / raw_file("roots").name
    if offline or (only and f.exists()):
        if not f.exists():
            raise SystemExit(f"{f} missing: step 1 has not been run")
        step1 = {"text": f.read_text(encoding="utf-8"), "reused": True}
    else:
        step1 = send(cl, request(TASK_A_ROOTS_PROMPT, roots_effort), f, "step 1 (root types)")
        calls.append({"step": 1, **{k: step1[k] for k in ("stop_reason", "seconds", "usage", "served_model")}})
    parsed1 = records(step1["text"], "root_types")
    roots = clean_roots(parsed1["root_types"])
    if not roots or step1.get("stop_reason") == "refusal":
        raise SystemExit(f"step 1 ended with stop_reason {step1.get('stop_reason')} and {len(roots)} root types; step 2 was not sent "
                         f"(the answer is in {f})")
    print(f"step 1: {len(roots)} root types: " + ", ".join(f'{r["id"]} ({len(r.get("inventory") or [])})' for r in roots),
          file=sys.stderr, flush=True)
    if only and (bad := [r for r in only if r not in {x["id"] for x in roots}]):
        raise SystemExit(f"--only names no root type of step 1: {', '.join(bad)}")

    # ---- step 2: the types of each root type
    # A saved answer is reused round by round. The number of rounds of the last run is in
    # types.json, so a file left by an older, longer run of the same root type is not read.
    saved_rounds: dict[str, int] = {}
    if json_out.exists():
        for c in json.loads(json_out.read_text(encoding="utf-8")).get("run", {}).get("per_call", []):
            if c.get("step") == 2:
                saved_rounds[c["root"]] = max(saved_rounds.get(c["root"], 0), c.get("round", 1))

    refused: dict[str, str] = {}                         # root id -> the error of its refused request

    def types_of(root: dict) -> dict:
        """Every round of one root type: {"root", "types", "notes", "rounds": [...]}. Once a
        request has been refused, no further root type is asked."""
        rid, got, notes, done_rounds = root["id"], [], [], []
        base = TASK_A_TYPES_PROMPT.format(roots=roots_text(roots), root_id=rid, root_name=root.get("name", rid),
                                          inventory="\n".join(f"- {x}" for x in root.get("inventory") or []) or "- (none listed)")
        reuse = offline or bool(only and rid not in only)
        for k in range(1, (saved_rounds.get(rid, rounds) if reuse else rounds) + 1):
            f = output_dir / raw_file(rid, k).name
            if reuse:
                if not f.exists():
                    break
                res = {"text": f.read_text(encoding="utf-8"), "stop_reason": "saved", "reused": True}
            else:
                if refused:
                    refused[rid] = "not asked after the refusal"
                    break
                user = base if k == 1 else base + TASK_A_TYPES_CONTINUE.format(done=", ".join(t["id"] for t in got) or "(none)")
                try:
                    res = send(cl, request(user, effort), f, f"step 2 ({rid}, round {k})")
                except Exception as e:                    # the request itself was refused; nothing was written
                    refused[rid] = f"{type(e).__name__}: {str(e)[:300]}"
                    print(f"step 2 ({rid}, round {k}): request refused ({refused[rid]})", file=sys.stderr, flush=True)
                    break
            p = records(res["text"], "types")
            new = [t for t in p["types"] if isinstance(t, dict) and (t.get("id") or t.get("name"))]
            got += new
            if p.get("coverage_notes"):
                notes.append(str(p["coverage_notes"]))
            done_rounds.append({"step": 2, "root": rid, "round": k, "records": len(new), "truncated": p["truncated"], "skipped": p["skipped"],
                                **{key: res[key] for key in ("stop_reason", "seconds", "usage", "served_model", "retried_after", "reused") if key in res}})
            if reuse:
                continue                                  # read every saved round
            if res["stop_reason"] != "max_tokens" or not new:
                break                                     # complete, refused, or nothing more can be had
        return {"root": rid, "types": got, "notes": notes, "rounds": done_rounds}

    per_root = []
    if not roots_only:
        done: dict[str, dict] = {}
        asked = [r for r in roots if not (offline or (only and r["id"] not in only))]
        if asked and step1.get("reused"):
            # Step 1 was not asked in this run, so nothing has written the cache yet. The first
            # root type is asked alone, as step 1 would have been: calls sent in parallel on a
            # cold cache would each pay to write the corpus.
            done[asked[0]["id"]] = types_of(asked[0])
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            rest = [r for r in roots if r["id"] not in done]
            done.update(zip((r["id"] for r in rest), ex.map(types_of, rest)))
        per_root = [done[r["id"]] for r in roots]
        if refused:
            first = next(v for v in refused.values() if v != "not asked after the refusal")
            answered = [r["id"] for r in roots if r["id"] not in refused]
            raise SystemExit(
                f"step 2 stopped: the API refused a request ({first}).\n"
                f"Answered and saved: {len(answered)} of {len(roots)} root types ({', '.join(answered) or 'none'}).\n"
                f"Not answered: {', '.join(refused)}.\n"
                f"{json_out.name} was not written. When the API accepts requests again, finish the run with the same "
                f"options and\n    --only {','.join(refused)}")

    # ---- merge: root types first, then the types of each root type, ids unique
    types, seen = [], set()

    def add(t: dict, root_id: str, is_root: bool) -> None:
        t = {k: v for k, v in t.items() if k != "inventory"}
        t["id"] = slug(t.get("id") or t.get("name"))
        if not is_root and t["id"] in {r["id"] for r in roots}:
            return                                        # the root type itself, repeated in a step-2 answer
        base, k = t["id"], 2
        while t["id"] in seen:
            t["id"], k = f"{base}_{k}", k + 1
        seen.add(t["id"])
        types.append({"id": t["id"], "name": t.get("name", ""), "root": root_id, "is_root": is_root,
                      **{k: v for k, v in t.items() if k not in ("id", "name", "root", "is_root")}})

    for r in roots:
        add(r, r["id"], True)
    for pr in per_root:
        for t in pr["types"]:
            add(t, pr["root"], False)
        calls += pr["rounds"]
    result = {"roots": [r["id"] for r in roots], "types": types,
              "inventory": {r["id"]: r.get("inventory") or [] for r in roots},
              "coverage_notes": {"step_1": parsed1.get("coverage_notes", ""), **{pr["root"]: pr["notes"] for pr in per_root}}}
    final = [next((c for c in reversed(calls) if c.get("root") == r["id"]), None) for r in roots]
    reasons = sorted({c["stop_reason"] for c in calls if c.get("step") == 1} | {c["stop_reason"] for c in final if c})
    usage = {k: sum((c.get("usage") or {}).get(k, 0) for c in calls) for k in USAGE_KEYS}
    meta = {"task": "A", "form": "types (nodes only); root types found by the model", "provider": "anthropic", "model": model,
            "served_model": next((c.get("served_model") for c in calls if c.get("served_model")), None),
            "effort": {"step_1": roots_effort, "step_2": effort}, "thinking": True if model.startswith(NO_DISABLE) else "adaptive",
            "stop_reason": reasons[0] if len(reasons) == 1 else ",".join(reasons), "max_tokens": limit,
            "calls": sum(1 for c in calls if not c.get("reused")), "seconds": round(time.time() - t0, 1),
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"), "usage": usage, "per_call": calls,
            "truncated_roots": [c["root"] for c in final if c and (c["stop_reason"] == "max_tokens" or c["truncated"])]}
    return result, meta


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--model", default="claude-fable-5-2")
    ap.add_argument("--roots-effort", default="high", choices=["low", "medium", "high", "xhigh", "max"], help="effort of step 1")
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"], help="effort of step 2")
    ap.add_argument("--max-tokens", type=int, default=128000, help="output limit per call, thinking included (model ceiling 128K)")
    ap.add_argument("--workers", type=int, default=3, help="root types asked in parallel in step 2")
    ap.add_argument("--rounds", type=int, default=3, help="calls per root type at most: the first, then one per cut-off answer")
    ap.add_argument("--only", default="", metavar="ROOT,ROOT", help="ask step 2 again for these root types; reuse every other saved answer")
    ap.add_argument("--roots-only", action="store_true", help="stop after step 1")
    ap.add_argument("--verify-only", action="store_true", help="rebuild types.json from the saved answers without calling the API")
    args = ap.parse_args()
    only = [slug(x) for x in args.only.split(",") if x.strip()]
    result, meta = run(args.model, args.roots_effort, args.effort, args.max_tokens, args.workers, args.rounds,
                       only=only, roots_only=args.roots_only, offline=args.verify_only)
    if args.verify_only and JSON_OUT.exists():
        meta = json.loads(JSON_OUT.read_text(encoding="utf-8")).get("run", meta)
    report = verify(result["types"], parse_corpus(load_corpus()))
    JSON_OUT.write_text(json.dumps({"run": meta, **result}, indent=2, ensure_ascii=False), encoding="utf-8")
    VERIFY_OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    by_root: dict[str, list[dict]] = {}
    for t in result["types"]:
        by_root.setdefault(t["root"], []).append(t)
    print(f"{'root type':40} types  with facet questions  inventory")
    for rid in result["roots"]:
        ts = by_root.get(rid, [])
        print(f"{rid[:40]:40} {len(ts) - 1:5d}  {sum(bool(t.get('facets')) for t in ts):20d}  {len(result['inventory'].get(rid, [])):9d}")
    print(f"\n{len(result['roots'])} root types, {len(result['types'])} types in all; citations {report['verified']}/{report['citations']} "
          f"verified ({report['exact']} exact, {report['relabelled']} relabelled; rejection rate {report['rejection_rate']}); "
          f"usage {meta['usage']}; stop={meta['stop_reason']}; cut off: {meta.get('truncated_roots') or 'none'}")
    print(f"-> {JSON_OUT}\n-> {VERIFY_OUT}")


if __name__ == "__main__":
    main()
