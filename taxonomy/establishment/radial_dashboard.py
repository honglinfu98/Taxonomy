"""Build the radial DAG dashboard: output/establishment/is_a_radial.html.

    python -m taxonomy.establishment.radial_dashboard [--run PATH] [--out PATH]

Draws the consolidated Task B DAG as a radial tree: DLT at the centre, the five categories on
the first ring, each category's root term types on the next, and every other term type one ring
outside its primary parent, so each category fills its own sector. Every edge of the DAG is
drawn and weighted, primary-parent edges solid and extra parents dashed. The page recomputes the
DAG metrics in the browser with the same code as the other two dashboards, and a click on a term
type shows its parents with weights, rationales and citations, its children and its values.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from taxonomy.establishment.is_a import JSON_OUT as IS_A_JSON
from taxonomy.establishment.term_types import JSON_OUT as TERM_TYPES_JSON
from taxonomy.llm_context import ROOT

HTML_OUT = ROOT / "output" / "establishment" / "is_a_radial.html"
TEMPLATE = Path(__file__).with_name("radial_template.html")


def build_data(run_path: Path) -> dict:
    tts = json.loads(TERM_TYPES_JSON.read_text(encoding="utf-8"))["term_types"]
    saved = json.loads(run_path.read_text(encoding="utf-8"))
    run = saved.get("run", {})
    dist = {(r["child"], e["parent"]): e for r in saved["is_a"] for e in r["distribution"]}
    pnone = {r["child"]: r.get("p_none", 0.0) for r in saved["is_a"]}
    nodes = [{"id": t["id"], "name": t["name"], "cat": t["applies_to"], "q": t["question"],
              "vals": [v["value"] for v in t["values"]], "pn": pnone.get(t["id"], 0.0)} for t in tts]
    edges = []
    for c, n in saved["dag"]["nodes"].items():
        for i, (p, w) in enumerate(n["parents"]):        # the first kept parent is the primary one
            e = dist.get((c, p), {})
            edges.append({"c": c, "p": p, "w": w, "k": 0 if i == 0 else 1, "r": e.get("rationale", ""),
                          "cv": sum(1 for x in e.get("citations", []) if x.get("verified")),
                          "cn": len(e.get("citations", []))})
    deep = run.get("provider") == "deepseek"
    try:
        shown = str(run_path.relative_to(ROOT))
    except ValueError:
        shown = str(run_path)
    return {"nodes": nodes, "edges": edges,
            "run": {"label": "DeepSeek Flash" if deep else run.get("model", ""), "model": run.get("model", ""),
                    "method": (f"token probabilities, mean of {run.get('orders')} option orders" if deep
                               else "probabilities written by the model"),
                    "date": (run.get("timestamp") or "")[:10], "file": shown,
                    "dropped": len(saved["dag"].get("dropped_for_cycle", []))}}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", default=str(IS_A_JSON), help="a Task B is_a.json")
    ap.add_argument("--out", default=str(HTML_OUT))
    a = ap.parse_args()
    data = build_data(Path(a.run).resolve())
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out = Path(a.out)
    out.write_text(html, encoding="utf-8")
    print(f"{len(data['nodes'])} term types, {len(data['edges'])} DAG edges -> {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
