"""Offline checks of Task C (v2): the descent, its outputs, resume and the cost cap, against a fake API.

    python tests/test_task_c.py

No request leaves the machine: `llm_modelflare.ask` is replaced by an answer derived from the item text
and the node's child types, so the same batch always gets the same answer. The checks use the first 40
papers of data/dlt_corpus/items/paper.jsonl and the real taxonomy of Tasks A and B.
"""
from __future__ import annotations

from itertools import islice
import hashlib
import json
import random
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from taxonomy import llm_modelflare as mf            # noqa: E402
from taxonomy.classification import task_c as tc    # noqa: E402

FILES = ("labels.jsonl", "traces.jsonl", "other_nodes.json", "classified_dag.json")
ROOT_BLOCKS = set()
CALLS = {"n": 0}


def fake_ask(cl, *, system, user, schema, model, effort, max_tokens):
    """Stands in for one API request. Each item is a kind of a child type with probability 0.15, else
    it stops; the answer is a function of the item text and the child list only."""
    CALLS["n"] += 1
    options = schema["properties"]["items"]["items"]["properties"]["chosen"]["items"]["properties"]["id"]["enum"]
    stop, children = options[-1], options[:-1]
    keys = schema["properties"]["items"]["items"]["properties"]["item"]["enum"]
    assert user[0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert "cache_control" not in user[1]
    assert user[1]["text"].endswith("Answer ONLY for item numbers: " + ", ".join(keys))
    blocks = user[0]["text"].split("\n[")
    if "none" in children:
        children = children[:-1]
        ROOT_BLOCKS.add(user[0]["text"])
    else:
        assert user[0]["text"] in ROOT_BLOCKS
    answer = []
    for k in keys:
        body = blocks[int(k)].split("Text: ", 1)[-1]
        rnd = random.Random(hashlib.sha256(body.encode()).hexdigest() + "|" + ",".join(children))
        chosen = [{"id": c, "confidence": round(rnd.random(), 2), "evidence": "stub"}
                  for c in children if rnd.random() < 0.15]
        if not chosen or rnd.random() < 0.05:
            chosen = [{"id": stop, "confidence": 0.5, "evidence": "stub"}]
        if "none" in options and k in ("1", "2"):
            chosen = [{"id": "none" if k == "1" else stop, "confidence": 1, "evidence": ""}]
        answer.append({"item": k, "chosen": chosen})
    usage = {"input": 100, "output": 100, "cache_read": 100, "cache_write_5m": 100, "cache_write_1h": 100}
    return {"text": json.dumps({"items": answer}), "stop_reason": "end_turn", "served_model": "stub",
            "usage": usage, "seconds": 0.1}


def main() -> int:
    failures = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'}  {name}{(' :: ' + detail) if detail else ''}")
        if not ok:
            failures.append(name)

    # ---- the price table and the usage keys agree
    u = {"input": 1_000_000, "output": 1_000_000, "cache_read": 1_000_000, "cache_write_5m": 1_000_000, "cache_write_1h": 1_000_000}
    check("cost of 1M tokens of each kind on Sonnet 5.6", abs(mf.cost(u) - (2 + 10 + 0.1 + 2.5 + 4)) < 1e-9, f"${mf.cost(u):.3f}")
    try:
        mf.cost({"input_tokens": 5})
        check("a usage row with the wrong keys is refused", False)
    except ValueError:
        check("a usage row with the wrong keys is refused", True)

    tc.mf.ask = fake_ask
    tc.mf.client = lambda: object()
    items_dir = Path(tempfile.mkdtemp())
    with (tc.ITEMS / "paper.jsonl").open(encoding="utf-8") as f:
        rows = list(islice(map(json.loads, f), 40))
    rows[0]['on_topic'] = False
    rows[1].pop('on_topic', None)
    with (items_dir / "paper.jsonl").open("w", encoding="utf-8") as f:
        for it in rows:
            f.write(json.dumps(it) + "\n")

    def args(tag: str, **kw):
        a = types.SimpleNamespace(model="claude-sonnet-5-6", effort="low", batch=5, workers=4, sources=["paper"],
                                  per_source=0, limit=0, context="both", max_cost=0.0, tag=tag,
                                  types=str(tc.TYPES_FILE), tree=str(tc.TREE_FILE), items=str(items_dir),
                                  progress=10 ** 9, retry_failed=False, dry_run=False)
        for k, v in kw.items():
            setattr(a, k, v)
        return a

    selected = tc.load_items(args('check', per_source=2))
    check('ignore legacy flags before applying the limit',
          [it['id'] for it in selected] == [it['id'] for it in rows[:2]] and all('on_topic' not in it for it in selected))
    (items_dir / 'labels.jsonl').write_text(json.dumps({'id': rows[0]['id']}) + '\n')
    check('exclude prior IDs before sampling',
          tc.load_items(args('check', exclude_run=[str(items_dir)], per_source=1))[0]['id'] == rows[1]['id'])
    tax = tc.Taxonomy(Path(tc.TYPES_FILE), Path(tc.TREE_FILE))

    # The item prefix must survive a node change for each source, even without a shared batch.
    for source in ("paper", "patent", "tweet"):
        block = tc.item_block([{"source": source, "title": "Example", "text": "Example text"}])
        root = tc.user_prompt(tax.describe(tc.ROOT_ID), block, ["1"])
        branch = tc.user_prompt(tax.describe(tax.roots[0]), block, ["1"])
        check(f"{source} has a stable individual one-hour prefix and a variable node question",
              root[0] == branch[0] and root[0]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
              and source in root[0]["text"] and "Example text" in root[0]["text"] and root[1] != branch[1])

    # ---- 1. a full run
    out = Path(tempfile.mkdtemp()) / "t"
    rc = tc.run(args(str(out)))
    check("a full run ends with status 0", rc == 0)
    labels = [json.loads(l) for l in open(out / "labels.jsonl", encoding="utf-8")]
    traces = {json.loads(l)["id"]: json.loads(l)["trace"] for l in open(out / "traces.jsonl", encoding="utf-8")}
    s = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    others = json.loads((out / "other_nodes.json").read_text(encoding="utf-8"))
    check("one label line per item", len(labels) == len(rows))
    check("the outputs are written", all((out / n).exists() for n in (*FILES, "summary.json", "report.md", "journal.jsonl", "config.json")))
    check("some items carry labels and some stop at 'other' nodes",
          s["leaf_labels"] > 0 and s["other_labels"] > 0 and others["count"] > 0,
          f"{s['labelled_items']} labelled, {s['leaf_labels']} leaf + {s['other_labels']} other labels, {s['off_topic']} off-topic")

    # ---- 2. the invariants
    bad = []
    for row in labels:
        i = row["id"]
        if row["off_topic"] and row["labels"]:
            bad.append(("labels on an off-topic item", i))
        seen = set()
        for l in row["labels"]:
            if l["id"] in seen:
                bad.append(("duplicate label", i, l["id"]))
            seen.add(l["id"])
            if l["kind"] == "leaf":
                if tax.children.get(l["id"]):
                    bad.append(("leaf label on a type that has child types", l["id"]))
                if l["parent"] not in tax.parents[l["id"]]:
                    bad.append(("leaf label under a type that is not its parent", l["id"]))
                if l["path"][-1] != l["id"]:
                    bad.append(("the path does not end at the label", l["id"]))
            else:
                if l["id"] != "other__" + l["parent"] or (l["parent"] != tc.ROOT_ID and not tax.children.get(l["parent"])):
                    bad.append(("bad 'other' label", l["id"]))
                if l["path"][:-1] != tax.path(l["parent"]):
                    bad.append(("wrong path of an 'other' label", l["id"]))
        paths = [l["path"] for l in row["labels"]]
        for p in paths:
            for q in paths:
                if p is not q and q[-1] in p[:-1]:
                    bad.append(("an ancestor is also a label", i, q[-1]))
        for l in row["labels"]:
            node, picked = l["path"][-2], l["path"][-1]
            d = [t for t in traces[i] if t["node"] == node]
            if not d or (l["kind"] == "leaf" and picked not in [c["id"] for c in d[0]["chosen"]]) or \
                    (l["kind"] == "other" and not d[0]["stop"]):
                bad.append(("label without the trace that justifies it", i, picked))
    check("labels are the furthest points reached: leaves or 'other' nodes, never an ancestor of another label", not bad, str(bad[:3]))
    check("every 'other' edge has weight null (held for Task D)", all(e["weight"] is None for e in others["edges"]))
    check("every 'other' label has its node in other_nodes.json",
          {l["id"] for r in labels for l in r["labels"] if l["kind"] == "other"} == {n["id"] for n in others["nodes"]})

    graph = json.loads((out / "classified_dag.json").read_text())
    ids = {n["id"] for n in graph["nodes"]}
    expected = {i: [] for i in ids}
    for row in labels:
        for label in row["labels"]:
            expected[label["id"]].append(row["id"])
    check("DAG nodes carry exactly their direct labels", all(
        n["item_ids"] == sorted(expected[n["id"]]) and n["items"] == len(expected[n["id"]]) for n in graph["nodes"]))
    check("DAG preserves Task B edges and connects all new nodes",
          graph["edges"][:len(tax.graph["edges"])] == tax.graph["edges"] and
          all(e["child"] in ids and e["parent"] in ids for e in graph["edges"]))
    check("root other is distinct from off-topic", labels[0]["off_topic"] and not labels[1]["off_topic"]
          and labels[1]["labels"][0]["id"] == tc.other_id(tc.ROOT_ID))
    check("one stable cache group per original batch", len(ROOT_BLOCKS) == 8)

    # ---- 3. resume
    before, snap = CALLS["n"], [(out / n).read_text(encoding="utf-8") for n in FILES]
    rc = tc.run(args(str(out)))
    check("a resumed run sends nothing and writes the same outputs",
          rc == 0 and CALLS["n"] == before and snap == [(out / n).read_text(encoding="utf-8") for n in FILES])

    # ---- 4. a changed setting is refused
    try:
        tc.run(args(str(out), batch=7))
        check("a resumed run with another batch size is refused", False)
    except SystemExit:
        check("a resumed run with another batch size is refused", True)

    # ---- 5. the cost cap
    out2 = Path(tempfile.mkdtemp()) / "t"
    rc = tc.run(args(str(out2), max_cost=0.002))
    part = sum(1 for _ in open(out2 / "journal.jsonl", encoding="utf-8"))
    check("a capped run stops with status 3 and keeps its partial outputs",
          rc == 3 and 0 < part < s["batches"] and sum(1 for _ in open(out2 / "labels.jsonl", encoding="utf-8")) == len(rows),
          f"{part} of {s['batches']} batches")
    before = CALLS["n"]
    rc = tc.run(args(str(out2)))
    full = [json.loads(l) for l in open(out2 / "labels.jsonl", encoding="utf-8")]
    check("the capped run resumes to the end and gives the labels of the uncapped run",
          rc == 0 and CALLS["n"] > before and {r["id"]: r["labels"] for r in full} == {r["id"]: r["labels"] for r in labels})

    print(f"\n{len(failures)} failed" if failures else "\nall checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
