"""Build the tree viewer of the taxonomy: runs/{run}/establishment/taxonomy_tree.html.

    python scripts/establish.py tree [--tag TAG] [--out PATH]

Embeds the types of Task A (types.json) and the edge weights of Task B (edges.json) into one
self-contained page. The page draws the whole tree as an outline under its root, "DLT taxonomy":
the root types of Task A on the first level and every other type under its parent, with the
weight of its is-a edge as a number and a bar. Levels fold, a search box filters by name, id or
alias, and a click on a type shows its definition, its facet questions, the statement of its
edge and the types directly under it.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from taxonomy.establishment.type_edges import OUT_DIR, TAXONOMY_NAME, TYPES_JSON, load_run, paths, taxonomy

TEMPLATE = Path(__file__).with_name("tree_template.html")


def html_out(tag: str = "") -> Path:
    return OUT_DIR / f"taxonomy_tree{'.' + tag if tag else ''}.html"


def build_data(tag: str = "") -> dict:
    data = json.loads(TYPES_JSON.read_text(encoding="utf-8"))
    saved = load_run(data, paths(tag)["json"])
    run, task_a = saved.get("run", {}), data.get("run", {})
    tax = taxonomy(data, saved["parents"], run.get("mode", "choice"))
    edge = {e["child"]: e for e in tax["edges"]}
    read = {c["child"]: c.get("orders") for r in saved["parents"] for c in r["children"]}
    by_id = {t["id"]: t for t in data["types"]}
    nodes = []
    for n in tax["nodes"]:                                   # Task A's order: root types first within each root
        e = edge.get(n["id"], {})
        nodes.append({"id": n["id"], "name": n["name"], "p": n["parent"], "d": n["definition"], "f": n["facets"],
                      "a": by_id[n["id"]].get("aliases") or [], "w": e.get("weight"), "s": e.get("siblings"),
                      "o": read.get(n["id"])})
    return {"name": TAXONOMY_NAME, "roots": tax["roots"], "nodes": nodes,
            "run": {"model": run.get("model", ""), "mode": run.get("mode", ""), "orders": run.get("orders"),
                    "per_question": run.get("per_question"), "date": (run.get("timestamp") or "")[:10],
                    "task_a_model": task_a.get("model", ""), "task_a_date": (task_a.get("timestamp") or "")[:10],
                    "file": paths(tag)["json"].name}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--tag", default="", help="read edges.TAG.json and write taxonomy_tree.TAG.html")
    ap.add_argument("--out", default="", help="write the page here instead")
    a = ap.parse_args()
    data = build_data(a.tag)
    out = Path(a.out) if a.out else html_out(a.tag)
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out.write_text(html, encoding="utf-8")
    weighed = sum(1 for n in data["nodes"] if n["w"] is not None)
    print(f"{len(data['nodes'])} types under {len(data['roots'])} root types, {weighed} weighted edges -> {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
