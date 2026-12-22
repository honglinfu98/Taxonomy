"""Build the interactive plot of the taxonomy DAG: runs/{run}/establishment/taxonomy_dag.html.

    python scripts/establish.py dag [--out PATH]

Draws the DAG of Tasks A and B as a node-link diagram on one self-contained page: "DLT taxonomy"
at the root, the root types of Task A around it and every other type one step outside its
parent. The width and the darkness of an edge show its weight. The page zooms and drags, folds
and unfolds a type on a double click, hides the edges below a chosen weight, finds a type by
name, id or alias, switches between a radial and a left-to-right layout, and shows the
definition, the facet questions and the edge of the selected type.

Every saved Task B run that weighed the whole tree over the current output of Task A is embedded
(edges.json first, then every edges.TAG.json), and the page switches between their weights.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from taxonomy.establishment.type_edges import OUT_DIR, TAXONOMY_NAME, TYPES_JSON, draft_tree

HTML_OUT = OUT_DIR / "taxonomy_dag.html"
TEMPLATE = Path(__file__).with_name("dag_plot_template.html")


def saved_runs(data: dict) -> list[tuple[Path, dict]]:
    """The Task B runs to plot: those over this output of Task A that weighed every parent type."""
    out = []
    for path in sorted(OUT_DIR.glob("edges*.json"), key=lambda p: (p.name != "edges.json", p.name)):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        run = saved.get("run") if isinstance(saved, dict) else None
        if not run or run.get("task") != "B" or run.get("only") or run.get("limit"):
            continue
        if run.get("task_a") != data.get("run", {}).get("timestamp"):
            print(f"skipped {path.name}: weighed over the Task A output of {run.get('task_a')}", file=sys.stderr)
            continue
        out.append((path, saved))
    return out


def build_data() -> dict:
    data = json.loads(TYPES_JSON.read_text(encoding="utf-8"))
    found = saved_runs(data)
    if not found:
        sys.exit(f"no Task B run over {TYPES_JSON.name} in {OUT_DIR}: run Task B first (python scripts/establish.py edges)")
    parent = draft_tree(data)
    nodes = [{"id": t["id"], "name": t.get("name", ""), "p": parent.get(t["id"]), "d": t.get("definition", ""),
              "f": t.get("facets") or [], "a": t.get("aliases") or []} for t in data["types"]]
    runs = []
    for path, saved in found:
        run = saved["run"]
        weight = {c["child"]: c["weight"] for r in saved["parents"] for c in r["children"]}
        runs.append({"model": run.get("model", ""), "date": (run.get("timestamp") or "")[:10], "mode": run.get("mode", ""),
                     "orders": run.get("orders"), "per_question": run.get("per_question"), "file": path.name,
                     "w": [weight.get(n["id"]) for n in nodes]})
    task_a = data.get("run", {})
    return {"name": TAXONOMY_NAME, "roots": data["roots"], "nodes": nodes, "runs": runs,
            "task_a": {"model": task_a.get("model", ""), "date": (task_a.get("timestamp") or "")[:10]}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(HTML_OUT), help="write the page here instead")
    a = ap.parse_args()
    data = build_data()
    out = Path(a.out)
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out.write_text(html, encoding="utf-8")
    print(f"{len(data['nodes'])} types under {len(data['roots'])} root types, weights of "
          f"{', '.join(r['model'] + ' (' + r['file'] + ')' for r in data['runs'])} -> {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
