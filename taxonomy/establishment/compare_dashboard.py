"""Build the run-comparison dashboard: output/establishment/is_a_compare.html.

    python -m taxonomy.establishment.compare_dashboard [--current PATH] [--baseline PATH]

Puts two Task B runs over the same Task A catalogue on one self-contained page: by default the
current run (output/establishment/is_a.json, DeepSeek token probabilities) and the Haiku 5.5 run
of 2026-10-26 that wrote its probabilities (output/establishment/repeats/is_a.haiku.json, saved
from git). The page re-runs is_a.consolidate() and dag_metrics in the browser for both runs,
compares their metrics at any display weight and per category, charts their weights against each
other, lists every term type's primary parent in both, and draws either DAG with a detail panel
that shows one term type's distribution in both runs side by side.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from taxonomy.establishment.is_a import JSON_OUT as IS_A_JSON
from taxonomy.establishment.term_types import JSON_OUT as TERM_TYPES_JSON
from taxonomy.evaluation.billing import price
from taxonomy.llm_context import ROOT

HTML_OUT = ROOT / "output" / "establishment" / "is_a_compare.html"
BASELINE_JSON = ROOT / "output" / "establishment" / "repeats" / "is_a.haiku.json"
TEMPLATE = Path(__file__).with_name("compare_template.html")


def run_data(path: Path) -> dict:
    """One run's weighted edges, P(none) per term type and run facts, in the page's shape."""
    saved = json.loads(path.read_text(encoding="utf-8"))
    run = saved.get("run", {})
    deep = run.get("provider") == "deepseek"
    edges, pn = [], {}
    for r in saved["is_a"]:
        pn[r["child"]] = r.get("p_none", 0.0)
        for e in r["distribution"]:
            if e["parent"] == "none":
                continue
            row = {"c": r["child"], "p": e["parent"], "w": e["probability"], "r": e.get("rationale", ""),
                   "cv": sum(1 for c in e.get("citations", []) if c.get("verified")), "cn": len(e.get("citations", []))}
            if deep:      # raw token probability and its range over the orderings
                ps = [o["p"].get(e["parent"], 0.0) for o in r.get("orders", []) if "p" in o]
                row["tp"] = r.get("token_distribution", {}).get(e["parent"])
                if ps:
                    row["lo"], row["hi"] = round(min(ps), 4), round(max(ps), 4)
            edges.append(row)
    model = run.get("model", "")
    return {"label": "DeepSeek Flash" if deep else ("Claude Haiku 5.5" if "haiku" in model else model),
            "method": (f"token probabilities, mean of {run.get('orders')} option orders" if deep
                       else "probabilities written by the model"),
            "model": model, "date": (run.get("timestamp") or "")[:10], "calls": run.get("calls", run.get("children")),
            "seconds": run.get("seconds"), "cost": round(price(run.get("usage", {}), model, long_prompt=True)[0], 2),
            "cites": run.get("citations"), "verified": run.get("citations_verified"),
            "orders": run.get("orders"), "file": str(path.relative_to(ROOT)), "edges": edges, "pn": pn}


def build_data(current: Path, baseline: Path) -> dict:
    tts = json.loads(TERM_TYPES_JSON.read_text(encoding="utf-8"))["term_types"]
    nodes = [{"id": t["id"], "name": t["name"], "cat": t["applies_to"], "q": t["question"],
              "vals": [v["value"] for v in t["values"]]} for t in tts]
    return {"nodes": nodes, "runs": [run_data(current), run_data(baseline)]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--current", default=str(IS_A_JSON), help="drawn in series colour 1")
    ap.add_argument("--baseline", default=str(BASELINE_JSON), help="drawn in series colour 2")
    ap.add_argument("--out", default=str(HTML_OUT))
    a = ap.parse_args()
    data = build_data(Path(a.current).resolve(), Path(a.baseline).resolve())
    html = TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out = Path(a.out)
    out.write_text(html, encoding="utf-8")
    print(f"{len(data['nodes'])} term types; " + "; ".join(f"{r['label']}: {len(r['edges'])} weighted edges" for r in data["runs"])
          + f" -> {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
