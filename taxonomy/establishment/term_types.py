"""Task A runner: generate term types from the cached corpus and verify every citation.

    python -m taxonomy.establishment.term_types [--model claude-haiku-5-5] [--effort high] [--max-tokens 120000] [--thinking]
    python -m taxonomy.establishment.term_types --provider deepseek --model deepseek-v4-pro [--by-category]
    python -m taxonomy.establishment.term_types --provider deepseek --model deepseek-v4-pro --by-category \
        --categories technology,activity --continue      # repair: go on with the saved partial answers of two categories

Writes runs/{run}/establishment/term_types.raw.txt (model text), term_types.json (parsed result plus
run metadata) and term_types.verification.json (per-citation check: the cited
document and section exist and the quote occurs in that section).

--provider deepseek (since 2026-12-21) sends the same instructions, corpus and task prompt to
DeepSeek with thinking disabled and streams the answer, which is written to disk as it arrives,
so a broken connection leaves the records received so far. max_tokens is what the 1M context
leaves, at most 384K. With --by-category the task is asked once per category (five calls in
sequence, answers in term_types.raw.<category>.txt): each call ends its user message with one
paragraph naming its category, so everything before that paragraph is shared and DeepSeek reads
it from its cache from the second call on. The records are merged in category order.

--by-category works on both providers. The first call runs alone, so that it puts the prompt
in the cache and a refusal or an empty answer stops the run before the other four are paid for;
on Claude the others then run two at a time (--workers). A DeepSeek answer whose connection ends
early is cut back to its last complete record and continued from there by chat prefix completion;
a Claude answer is asked once more. --categories asks only the named categories and reuses the
saved answers of the others, and with --continue (DeepSeek) it continues their saved partial
answers instead of asking again.

DeepSeek's cache needs time for a prompt of this size. On 2026-12-21 a second request sent 10
seconds after the first read 120K of the 497K prompt tokens from the cache, and one sent four
minutes later read all of them. The runner therefore leaves at least a second per 5,000 prompt
tokens between the start of the first call and the second, and prints for every call the share
of the prompt read from the cache. A Task B run started afterwards begins its system message
with the same instructions and corpus and reads that part from the cache as well.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from taxonomy import llm_deepseek as deepseek
from taxonomy.llm_context import build_request, client, load_corpus
from taxonomy.settings import OUTPUT
from taxonomy.establishment.prompts import TASKS, for_category, with_manifest

PROVIDERS = {"anthropic": "claude-haiku-5-5", "deepseek": deepseek.DEFAULT_MODEL}   # default model per provider
OUT_DIR = OUTPUT / "establishment"
RAW_OUT = OUT_DIR / "term_types.raw.txt"
JSON_OUT = OUT_DIR / "term_types.json"
VERIFY_OUT = OUT_DIR / "term_types.verification.json"

DOC_RE = re.compile(r'<document index="(\d+)"([^>]*)>\n(.*?)\n</document>', re.S)
SEC_RE = re.compile(r'<section label="([^"]*)">\n(.*?)\n</section>', re.S)


def parse_corpus(text: str) -> dict[int, dict[str, str]]:
    """{doc index: {section label: section text}} from the XML-tagged corpus."""
    return {int(m.group(1)): {s.group(1): s.group(2) for s in SEC_RE.finditer(m.group(3))}
            for m in DOC_RE.finditer(text)}


def manifest(text: str, docs: dict[int, dict[str, str]]) -> str:
    """One line per document: index, title, and its exact section labels."""
    titles = {int(m.group(1)): re.search(r'title="([^"]*)"', m.group(2)).group(1) for m in DOC_RE.finditer(text)}
    return "\n".join(f"doc {i} ({titles[i][:70]}): " + " | ".join(f'"{lab}"' for lab in secs)
                     for i, secs in docs.items())


def norm(s: str) -> str:
    """Lower-case alphanumerics only, no spaces: immune to line breaks, hyphenation, spacing
    artefacts of PDF extraction ('ve hicle', 'protocol-\nengineered') and punctuation."""
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def quote_found(quote: str, section: str, shingle: int = 12, threshold: float = 0.8) -> bool:
    """Exact (normalised) substring, else >= 80% of the quote's 12-char shingles occur inside one
    window of the section twice the quote's length. Localising the matches tolerates footnote
    markers and short insertions but rejects paraphrases stitched from phrases found elsewhere."""
    q, sec = norm(quote), norm(section)
    if len(q) < shingle:
        return bool(q) and q in sec
    if q in sec:
        return True
    grams = [q[i:i + shingle] for i in range(0, len(q) - shingle + 1)]
    hits = sorted({(m.start(), i) for i, g in enumerate(grams) for m in re.finditer(re.escape(g), sec)})
    if not hits:
        return False
    window, best, j = 2 * len(q), 0, 0
    for i, (pos, _) in enumerate(hits):
        while hits[j][0] < pos - window:
            j += 1
        best = max(best, len({gi for _, gi in hits[j:i + 1]}))
    return best / len(grams) >= threshold


def verify(result: dict, docs: dict[int, dict[str, str]]) -> dict:
    """Check every citation in place. Sets c["verified"] on each citation; when the quote is
    found in the cited document under a different label, repairs c["section"] and keeps the
    model's label in c["cited_section"] (status "relabelled", counted as verified)."""
    checks = []
    for tt in result.get("term_types", []):
        cites = [("type", c) for c in tt.get("citations", [])]
        for v in tt.get("values", []):
            cites += [(f"value:{v.get('value', '')}", c) for c in v.get("citations", [])]
        for where, c in cites:
            doc = docs.get(c.get("doc"))
            quote = c.get("quote", "")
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
            checks.append({"term_type": tt.get("id"), "where": where, "status": status, **c})
    n = len(checks)
    ok = sum(1 for c in checks if c["verified"])
    return {"citations": n, "verified": ok, "exact": sum(1 for c in checks if c["status"] == "ok"),
            "relabelled": sum(1 for c in checks if c["status"] == "relabelled"),
            "rejection_rate": round(1 - ok / n, 4) if n else None,
            "rejected": [c for c in checks if not c["verified"]]}


LIST_KEY = re.compile(r'"(?:facets|term_types)"\s*:\s*\[')     # start of the list of records in an answer


def legacy_shape(d: dict) -> dict:
    """Store an answer under the key names every reader of term_types.json uses.

    Since 2026-12-21 the Task A prompt asks for "facets", each with "parent_type" and a list of
    "types" whose names are under "type" (a type is a class of things, a facet the question that
    divides its parent type). On disk a facet is one record of "term_types", its types are its
    "values" with the name under "value", and the parent type is also kept under "asked_of",
    the field the prompts of 2026-12-20 used for it. An answer in the earlier keys is returned as is."""
    if isinstance(d, dict) and "facets" in d and "term_types" not in d:
        d = {("term_types" if k == "facets" else k): v for k, v in d.items()}
    for rec in d.get("term_types") or [] if isinstance(d, dict) else []:
        if not isinstance(rec, dict):
            continue
        if "types" in rec and "values" not in rec:
            types = rec.pop("types")
            rec["values"] = [({"value": t.get("type", t.get("name", "")), **{k: v for k, v in t.items() if k != "type"}}
                              if isinstance(t, dict) else {"value": str(t), "definition": "", "citations": []})
                             for t in types or []]
        if rec.get("parent_type") and not rec.get("asked_of"):
            rec["asked_of"] = rec["parent_type"]
    return d


def extract_json(text: str) -> dict:
    """Parse the model's JSON, in the stored key names (legacy_shape); if it is truncated,
    salvage every complete record."""
    text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip())
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        sys.exit("model output contains no JSON object; see " + str(RAW_OUT))
    try:
        return legacy_shape(json.loads(text[start:end + 1]))
    except json.JSONDecodeError:
        pass
    # Not one valid JSON object: read the records of "term_types" one by one. A record that does
    # not parse is skipped and reading resumes at the next record (a nested object never has an
    # "id" key), so one malformed record in a long answer does not cost the records after it. A
    # failure with no record after it is the cut-off end of a truncated answer.
    m = LIST_KEY.search(text)
    arr = m.end() - 1 if m else text.find("[")
    dec, pos, items, skipped, truncated = json.JSONDecoder(), arr + 1, [], 0, False
    record = re.compile(r'\{\s*"id"\s*:')
    while True:
        m = re.compile(r"\s*,?\s*").match(text, pos)
        pos = m.end()
        if pos >= len(text) or text[pos] != "{":
            truncated = truncated or pos >= len(text)
            break
        try:
            obj, pos = dec.raw_decode(text, pos)
        except json.JSONDecodeError:
            nxt = record.search(text, pos + 1)
            if nxt is None:
                truncated = True
                break
            skipped, pos = skipped + 1, nxt.start()
            continue
        items.append(obj)
    print(f"WARNING: the answer is not one valid JSON object; kept {len(items)} complete term types"
          + (f", skipped {skipped} malformed" if skipped else "") + (", the end is cut off" if truncated else ""), file=sys.stderr)
    return legacy_shape({"term_types": items, "coverage_notes": "", "truncated": truncated, "salvaged": True,
                         "skipped_records": skipped})


CATEGORIES = ["asset", "technology", "actor", "activity", "obligation_or_risk"]
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
NO_DISABLE = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5", "claude-mythos-5")   # prefixes: thinking cannot be disabled
ABNORMAL = ("stream_ended", "stream_error")      # the connection ended before the model finished its answer
CONTINUATIONS = 4                                # DeepSeek: times a broken answer is continued from the text received
CLAUDE_CONTEXT = 1_000_000


def continuation_prefix(text: str, inside: bool = False) -> str:
    """The part of a broken answer that DeepSeek can continue: everything up to the end of the last
    complete record of the list ("facets", earlier "term_types"), followed by a comma. Tests on deepseek-v4-pro (2026-12-21): a
    prefix that ends inside a word, or on the closing brace of a record, gets an empty continuation;
    one that ends on the comma after a record was continued correctly four times out of four.
    Returns "" when no record is complete; the answer is then asked again from the start.

    `inside=True` cuts later, after the last line of the text that ends with a comma, which is
    normally inside the record that was being written when the connection broke. It is the second
    try when the model adds nothing after the last complete record although the answer went on."""
    if inside:
        cut = max(text.rfind(",\n"), text.rfind(",\r\n"))
        return text[:cut + 1] if cut > 0 else ""
    m = LIST_KEY.search(text)
    if not m:
        return ""
    arr = m.end() - 1
    dec, pos, end = json.JSONDecoder(), arr + 1, -1
    while True:
        pos = re.compile(r"\s*,?\s*").match(text, pos).end()
        if pos >= len(text) or text[pos] != "{":
            break
        try:
            _, pos = dec.raw_decode(text, pos)
        except json.JSONDecodeError:
            break
        end = pos
    return text[:end] + "," if end > 0 else ""


def is_complete(text: str) -> bool:
    """True when an answer is one valid JSON object (code fences aside)."""
    t = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text.strip())
    try:
        return isinstance(json.loads(t[t.find("{"):t.rfind("}") + 1]), dict)
    except json.JSONDecodeError:
        return False


def merge_categories(parts: list[tuple[str, str]]) -> dict:
    """One Task A result from the answers of the per-category calls: the records in category
    order with ids made unique, each category's own inventory list, and the notes joined."""
    out = {"inventory": {}, "term_types": [], "coverage_notes": "", "truncated": False, "skipped_records": 0}
    seen, notes = set(), []
    for cat, text in parts:
        try:
            d = extract_json(text)
        except SystemExit:
            d = {"truncated": True}
            notes.append(f"[{cat}] the answer holds no JSON object")
        inv = d.get("inventory") if isinstance(d.get("inventory"), dict) else {}
        out["inventory"][cat] = inv.get(cat) or [x for v in inv.values() if isinstance(v, list) for x in v]
        for t in d.get("term_types") or []:
            if not isinstance(t, dict) or not t.get("id"):
                continue
            base, k = t["id"], 2
            while t["id"] in seen:
                t["id"], k = f"{base}_{k}", k + 1
            seen.add(t["id"])
            out["term_types"].append(t)
        if d.get("coverage_notes"):
            notes.append(f"[{cat}] {d['coverage_notes']}")
        out["truncated"] = out["truncated"] or bool(d.get("truncated"))
        out["skipped_records"] += d.get("skipped_records", 0)
    out["coverage_notes"] = "\n".join(notes)
    return out


def raw_file(cat: str | None):
    """Where the answer of one call is written: term_types.raw.txt, or term_types.raw.<category>.txt."""
    return RAW_OUT.with_name(RAW_OUT.name[:-len(".txt")] + f".{cat}.txt") if cat else RAW_OUT


class _Sink:
    """Writes an answer to disk as it arrives and reports progress once a minute."""

    def __init__(self, cat: str | None, start: str = "") -> None:
        self.label, self.parts, self.n = cat or "answer", [start] if start else [], len(start)
        self.t0 = self.last = time.time()
        self.f = raw_file(cat).open("w", encoding="utf-8")
        self.f.write(start)                               # a saved partial answer that is being continued

    def restart(self, text: str) -> None:
        """Replace what was received so far by `text` (the part of a broken answer that is kept)."""
        self.f.close()
        self.parts, self.n = [text] if text else [], len(text)
        self.f = raw_file(None if self.label == "answer" else self.label).open("w", encoding="utf-8")
        self.f.write(text)

    def __call__(self, piece: str) -> None:
        self.f.write(piece)
        self.parts.append(piece)
        self.n += len(piece)
        if time.time() - self.last >= 60:
            self.f.flush()
            print(f"  {self.label}: {self.n:,} characters received ({time.time() - self.t0:.0f}s)", file=sys.stderr, flush=True)
            self.last = time.time()

    def done(self, stop_reason: str, usage: dict, served: str | None, error: str | None = None) -> dict:
        self.f.close()
        usage = {k: usage.get(k) or 0 for k in USAGE_KEYS}
        n_prompt = usage["input_tokens"] + usage["cache_creation_input_tokens"] + usage["cache_read_input_tokens"]
        print(f"{self.label}: stop_reason {stop_reason}; prompt {n_prompt:,} tokens, "
              f"{usage['cache_read_input_tokens'] / n_prompt if n_prompt else 0:.1%} read from cache, "
              f"{usage['cache_creation_input_tokens']:,} written to cache; {usage['output_tokens']:,} output tokens; "
              f"{time.time() - self.t0:.0f}s" + (f"; {error}" if error else ""), file=sys.stderr, flush=True)
        return {"text": "".join(self.parts), "stop_reason": stop_reason, "usage": usage, "served_model": served,
                "seconds": round(time.time() - self.t0, 1), "error": error}


def run_task_a(provider: str, model: str, *, effort: str = "high", max_tokens: int = 0, thinking: bool = False,
               by_category: bool = False, only: list[str] | None = None, workers: int = 2,
               continue_saved: bool = False) -> tuple[dict, dict]:
    """Task A on either provider: (parsed result, run metadata).

    One streamed call, or with `by_category` one call per category. The first call runs alone: it
    puts the instructions and the corpus in the provider's cache, and if its answer is a refusal or
    holds no record the run stops before the other calls are paid for. The other calls follow, in
    sequence on DeepSeek and `workers` at a time on Claude. A call whose connection ends before the
    model has finished is continued from the text received (DeepSeek) or asked once more (Claude).
    `only` names the categories to ask; the saved answers of the others are reused, which repairs
    one failed category without paying for the rest. With `continue_saved` (DeepSeek) the saved
    partial answers of the `only` categories are continued instead of being asked again."""
    instructions, prompt = TASKS["A"]
    corpus = load_corpus()
    prompt = with_manifest(prompt, manifest(corpus, parse_corpus(corpus)))
    cats = CATEGORIES if by_category else [None]
    todo = [c for c in cats if not only or c in only]
    previous = {}
    if by_category and only and JSON_OUT.exists():
        previous = {c.get("category"): c for c in json.loads(JSON_OUT.read_text(encoding="utf-8")).get("run", {}).get("per_call", [])}
    RAW_OUT.parent.mkdir(parents=True, exist_ok=True)
    user = lambda cat: for_category(prompt, cat) if cat else prompt       # noqa: E731
    resume = {c: raw_file(c).read_text(encoding="utf-8") for c in todo if continue_saved and raw_file(c).exists()}

    if provider == "deepseek":
        system = deepseek.system_text(instructions)
        # The prompt length is not known before the first call: count it generously at 3.5 characters
        # per token (4.66 were measured on 2026-12-21), for the room left in the context, for the pause
        # that lets the cache be built, and for the balance check (the prompt uncached once, cached for
        # the later calls, and 80K output tokens per call; the single call of 2026-12-21 wrote 28K).
        n_in = (len(system) + len(prompt)) / 3.5
        limit = min(max_tokens or deepseek.MAX_OUTPUT_TOKENS, deepseek.MAX_OUTPUT_TOKENS, int(deepseek.CONTEXT_TOKENS - n_in - 2000))
        rate = deepseek.prices(model)
        deepseek.wait_for_balance(n_in * (rate["input"] + (len(todo) - 1) * rate["cache_read"]) + len(todo) * 80_000 * rate["output"],
                                  0, f"Task A ({len(todo)} call{'s' if len(todo) > 1 else ''})")
        settle, workers, effort_used, thinks = n_in / 5000, 1, "none (thinking disabled)", False

        def ask(cat: str | None) -> dict:
            # A connection that ends before the model has finished is not asked again from the start:
            # the answer is cut back to its last complete record and sent as the beginning of the
            # reply (chat prefix completion), and the model continues it, up to CONTINUATIONS times.
            # On 2026-12-21 three of five per-category streams broke 160 to 430 seconds into the answer.
            saved = resume.get(cat, "")
            if saved and is_complete(saved):                              # nothing to continue
                sink = _Sink(cat, saved)
                return {**sink.done("stop", {}, None), "seconds": 0.0}
            partial = saved                                               # the text as received, before it is cut back
            sink = _Sink(cat, continuation_prefix(saved))
            usage, n_cont, inside_tried, closed = dict.fromkeys(USAGE_KEYS, 0), 0, False, False
            while True:
                prefix = "".join(sink.parts)
                res = deepseek.chat_stream([{"role": "system", "content": system}, {"role": "user", "content": user(cat)}],
                                           model=model, max_tokens=limit, on_text=sink, assistant_prefix=prefix or None)
                usage = {k: usage[k] + v for k, v in deepseek.usage_row(res["usage"]).items()}
                if res["finish_reason"] not in ABNORMAL:
                    alt = continuation_prefix(partial, inside=True)
                    if not res["content"] and prefix and not inside_tried and len(alt) > len(prefix):
                        # nothing was added after the last complete record, but the answer had gone on:
                        # continue inside the record that was being written
                        inside_tried = True
                        print(f"{cat or 'answer'}: nothing was added after the last complete record; continuing inside the "
                              f"next one, at {len(alt):,} characters", file=sys.stderr, flush=True)
                        sink.restart(alt)
                        continue
                    break
                if n_cont == CONTINUATIONS:
                    break
                n_cont += 1
                partial, inside_tried = "".join(sink.parts), False
                keep = continuation_prefix(partial)
                print(f"{cat or 'answer'}: the connection ended after {sink.n:,} characters ({res['error']}); continuing after the last "
                      f"complete record, at {len(keep):,} characters ({n_cont}/{CONTINUATIONS})", file=sys.stderr, flush=True)
                sink.restart(keep)
            text = "".join(sink.parts)
            if res["finish_reason"] == "stop" and not is_complete(text) and text.rstrip().endswith("},"):
                # the model added nothing after the last complete record: the list is taken as complete
                sink.restart(text.rstrip()[:-1] + "\n  ]\n}")
                closed = True
            out = sink.done(res["finish_reason"], usage, res["model"], res["error"])
            if n_cont or saved:
                out["continued"] = n_cont + bool(saved)
            if closed:
                out["closed_by_runner"] = True
            return out
    else:
        cl = client()
        # Haiku 5.5 thinks by default; on the 235K-token corpus adaptive thinking ran past 100K tokens
        # without emitting any text, so thinking is off unless --thinking is given. Models that
        # cannot switch it off (NO_DISABLE) think adaptively, and their thinking counts in max_tokens.
        thinks = model.startswith(NO_DISABLE) or thinking
        extra = {} if model.startswith(NO_DISABLE) else {"thinking": {"type": "adaptive"} if thinking else {"type": "disabled"}}
        limit, settle, effort_used = max_tokens or 120000, 0.0, effort
        build = lambda cat: build_request(instructions, user(cat), model=model, max_tokens=limit, effort=effort, **extra)   # noqa: E731
        try:                                            # exact prompt length: free, and it sets the room left for the answer
            req = build(todo[0] if todo else None)
            n_in = cl.messages.count_tokens(model=model, system=req["system"], messages=req["messages"]).input_tokens
            limit = min(limit, CLAUDE_CONTEXT - n_in - 1000)
            print(f"prompt: {n_in:,} tokens on {model}; max_tokens {limit:,} per call, {len(todo)} call{'s' if len(todo) > 1 else ''}", file=sys.stderr, flush=True)
        except Exception as e:                          # an SDK without count_tokens, or the endpoint refusing the model
            print(f"prompt length not counted ({type(e).__name__}: {str(e)[:120]})", file=sys.stderr, flush=True)
        if limit < 1000:
            raise SystemExit(f"the prompt leaves no room for an answer in the {CLAUDE_CONTEXT:,}-token context")

        def ask(cat: str | None) -> dict:
            sink = _Sink(cat)
            try:
                with cl.messages.stream(**build(cat)) as stream:          # streaming: long outputs, no request timeout
                    for piece in stream.text_stream:
                        sink(piece)
                    msg = stream.get_final_message()
            except Exception as e:
                if not sink.parts:
                    sink.f.close()
                    raise                                                 # nothing arrived: an error of the request itself
                return sink.done("stream_error", {}, None, f"{type(e).__name__}: {str(e)[:200]}")
            u = msg.usage
            return sink.done(msg.stop_reason, {k: getattr(u, k, 0) for k in USAGE_KEYS}, msg.model)

    if limit < 1000:
        raise SystemExit(f"the prompt leaves no room for an answer in the context of {model}")

    def ask_twice(cat: str | None) -> dict:
        res = ask(cat)
        if res["stop_reason"] in ABNORMAL and provider != "deepseek":     # Claude takes no prefix: ask again from the start
            print(f"{cat or 'answer'}: the connection ended before the answer was complete; asking once more", file=sys.stderr, flush=True)
            first, res = res, ask(cat)
            res["usage"] = {k: res["usage"][k] + first["usage"][k] for k in USAGE_KEYS}
            res["retried_after"] = first["error"] or first["stop_reason"]
        return res

    t0, done = time.time(), {}
    if todo:
        r = done[todo[0]] = ask_twice(todo[0])
        if len(todo) > 1:
            try:
                n_first = len(extract_json(r["text"]).get("term_types") or [])
            except SystemExit:
                n_first = 0
            if r["stop_reason"] == "refusal" or not n_first:
                raise SystemExit(f"the first call ({todo[0]}) ended with stop_reason {r['stop_reason']} and {n_first} records; "
                                 f"the other {len(todo) - 1} calls were not sent")
            if time.time() - t0 < settle:                                 # give DeepSeek's cache time to be built
                time.sleep(settle - (time.time() - t0))
            if workers > 1:
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    for cat, res in zip(todo[1:], ex.map(ask_twice, todo[1:])):
                        done[cat] = res
            else:
                for cat in todo[1:]:
                    done[cat] = ask_twice(cat)

    parts, calls = [], []
    for cat in cats:
        if cat in done:
            r = done[cat]
            parts.append((cat, r["text"]))
            calls.append({"category": cat, **{k: r[k] for k in ("stop_reason", "seconds", "usage", "served_model")},
                          **({"error": r["error"]} if r["error"] else {}),
                          **({"retried_after": r["retried_after"]} if r.get("retried_after") else {}),
                          **({"continued": r["continued"]} if r.get("continued") else {}),
                          **({"closed_by_runner": True} if r.get("closed_by_runner") else {})})
        else:                                                             # not asked in this run: the saved answer
            f = raw_file(cat)
            parts.append((cat, f.read_text(encoding="utf-8") if f.exists() else ""))
            calls.append({**(previous.get(cat) or {"category": cat, "stop_reason": "missing" if not f.exists() else "unknown",
                                                    "usage": dict.fromkeys(USAGE_KEYS, 0)}), "reused": True})
    if by_category:
        result = merge_categories(parts)
        RAW_OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")   # what --verify-only reads
    else:
        result = extract_json(parts[0][1])
    reasons = sorted({c["stop_reason"] for c in calls})
    meta = {"task": "A", "provider": provider, "model": model, "served_model": next((c.get("served_model") for c in calls if c.get("served_model")), None),
            "effort": effort_used, "thinking": thinks, "stop_reason": reasons[0] if len(reasons) == 1 else ",".join(reasons),
            "by_category": by_category, "max_tokens": limit,
            "prompt_tokens": max(sum(c["usage"].get(k, 0) for k in USAGE_KEYS if k != "output_tokens") for c in calls),
            "calls": len(done), "seconds": round(time.time() - t0, 1),
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "usage": {k: sum(c["usage"].get(k, 0) for c in calls) for k in USAGE_KEYS}, "per_call": calls}
    if any(c["stop_reason"] in ("max_tokens", "length") for c in calls):
        print("WARNING: an answer was cut off at max_tokens; the complete records are kept", file=sys.stderr)
    if any(c["stop_reason"] in ABNORMAL + ("refusal", "missing") for c in calls):
        print(f"WARNING: not every answer is complete ({meta['stop_reason']}); repair with --by-category --categories <name>", file=sys.stderr)
    return result, meta


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--provider", default="anthropic", choices=sorted(PROVIDERS),
                    help="anthropic (default) or deepseek (streamed, thinking disabled)")
    ap.add_argument("--model", default="", help="default: claude-haiku-5-5 (anthropic) or deepseek-flash (deepseek)")
    ap.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"], help="anthropic only")
    ap.add_argument("--max-tokens", type=int, default=0,
                    help="default: 120000 on anthropic (ceiling 128K); on deepseek what the 1M context leaves, at most 384K")
    ap.add_argument("--thinking", action="store_true", help="anthropic only: enable adaptive thinking (counts toward max-tokens)")
    ap.add_argument("--by-category", action="store_true",
                    help="one call per category instead of one call for all five; the calls share the cached prompt")
    ap.add_argument("--categories", default="", metavar="A,B",
                    help="with --by-category: ask only these categories and reuse the saved answers of the others")
    ap.add_argument("--continue", dest="continue_saved", action="store_true",
                    help="deepseek with --categories: continue the saved partial answers instead of asking those categories again")
    ap.add_argument("--workers", type=int, default=2,
                    help="anthropic with --by-category: parallel calls once the first call has written the cache")
    ap.add_argument("--verify-only", action="store_true", help="re-verify runs/<run>/establishment/term_types.raw.txt without calling the API")
    ap.add_argument("--tag", default=None, help="write to runs/<run>/establishment/repeats/term_types.<tag>.* instead of the main outputs")
    args = ap.parse_args()
    model = args.model or PROVIDERS[args.provider]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    global RAW_OUT, JSON_OUT, VERIFY_OUT
    if args.tag:
        rep = OUT_DIR / "repeats"
        rep.mkdir(exist_ok=True)
        RAW_OUT, JSON_OUT, VERIFY_OUT = (rep / f"term_types.{args.tag}.raw.txt", rep / f"term_types.{args.tag}.json",
                                         rep / f"term_types.{args.tag}.verification.json")

    result = None
    only = [c for c in args.categories.split(",") if c]
    if only and not args.by_category or any(c not in CATEGORIES for c in only):
        ap.error(f"--categories needs --by-category and names from {', '.join(CATEGORIES)}")
    if args.continue_saved and (not only or args.provider != "deepseek"):
        ap.error("--continue needs --provider deepseek and --categories")
    if args.verify_only:
        text, meta = RAW_OUT.read_text(encoding="utf-8"), json.loads(JSON_OUT.read_text())["run"]
    else:
        result, meta = run_task_a(args.provider, model, effort=args.effort, max_tokens=args.max_tokens, thinking=args.thinking,
                                  by_category=args.by_category, only=only, workers=max(1, args.workers),
                                  continue_saved=args.continue_saved)
    if result is None:
        result = extract_json(text)
    report = verify(result, parse_corpus(load_corpus()))
    JSON_OUT.write_text(json.dumps({"run": meta, **result}, indent=2, ensure_ascii=False), encoding="utf-8")
    VERIFY_OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{'id':40} {'applies_to':18} vals cites docs")
    for tt in result["term_types"]:
        n_c = len(tt.get("citations", [])) + sum(len(v.get("citations", [])) for v in tt.get("values", []))
        print(f"{tt['id'][:40]:40} {tt.get('applies_to', '')[:18]:18} {len(tt.get('values', [])):4d} {n_c:5d} "
              f"{len(tt.get('sources', {}).get('documents', [])):4d}")
    print(f"\n{len(result['term_types'])} term types; citations {report['verified']}/{report['citations']} verified "
          f"({report['exact']} exact, {report['relabelled']} relabelled; rejection rate {report['rejection_rate']}); "
          f"usage {meta['usage']}; stop={meta['stop_reason']}")
    print(f"-> {JSON_OUT}\n-> {VERIFY_OUT}")


if __name__ == "__main__":
    main()
