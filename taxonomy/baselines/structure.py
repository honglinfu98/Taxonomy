"""Task B (is-a DAG) over a baseline catalogue, so its structure can be measured like ours.

    python -m taxonomy.baselines.structure zeroshot [rag raptor tnt] [--provider deepseek|anthropic] [--workers 8]

Runs Task B exactly as taxonomy.establishment.is_a does, through its run_task_b (cached corpus +
the catalogue as a second cached block, per term type over the candidates of its category; by
default DeepSeek token probabilities averaged over five option orders, or with --provider
anthropic the verbalised Haiku prompt), consolidates the acyclic DAG and computes the same metrics (bits per descent, reach-a-leaf AUC, effective leaves). Writes
runs/{run}/baselines/<name>/dag.json in the evolution dag.json shape. Task B is corpus-grounded for
every catalogue, including the zero-shot and TnT-LLM ones that were built without it: the
comparison is of the Task A stage, with the hierarchy stage held fixed.
"""
from __future__ import annotations

import argparse
import json
import time

from taxonomy.baselines.common import OUT, load_catalogue
from taxonomy.establishment.dag_metrics import summary
from taxonomy.establishment.is_a import PROVIDERS, all_metrics, consolidate, run_task_b
from taxonomy.establishment.term_types import parse_corpus
from taxonomy.evaluation.billing import price
from taxonomy.llm_context import load_corpus


def run(name: str, provider: str, model: str, effort: str, k: int, workers: int, orders: int = 5,
        min_p: float = 0.01, temperature: float = 1.0, seed: int = 0) -> dict:
    model = model or PROVIDERS[provider]
    tts = load_catalogue(name)["term_types"]
    by_id = {t["id"]: t for t in tts}
    docs = parse_corpus(load_corpus())
    t0 = time.time()
    results, usage, n_cit = run_task_b(tts, tts, docs, provider=provider, model=model, effort=effort, k=k, workers=workers,
                                       orders=orders, temperature=temperature, min_p=min_p, seed=seed)
    dag = consolidate(results)
    metrics = all_metrics(results, dag)
    nodes = dag["nodes"]
    u = {"input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0),
         "cache_write": usage.get("cache_creation_input_tokens", 0), "cache_read": usage.get("cache_read_input_tokens", 0)}
    deep = provider == "deepseek"
    out = {"relation": "is-a", "catalogue": name, "run": {"task": "B", "provider": provider, "model": model,
                                                         "effort": "none (thinking disabled)" if deep else effort, "k": k,
                                                         **({"orders": orders, "min_p": min_p, "temperature": temperature,
                                                             "seed": seed} if deep else {}),
                                                         "calls": len(tts) * (orders if deep else 1),
                                                         "citations": n_cit[0], "citations_verified": n_cit[1], "usage": u,
                                                         "cost_usd": round(price(u, model, long_prompt=True)[0], 4), "wall_seconds": round(time.time() - t0, 1)},
           "nodes": [{"id": c, "name": by_id[c]["name"], "category": by_id[c]["applies_to"], "question": by_id[c]["question"],
                      "root": not nodes[c]["parents"], "p_none": nodes[c]["p_none"]} for c in nodes],
           "edges": [{"child": c, "parent": q, "probability": p} for c in nodes for q, p in nodes[c]["parents"]],
           "ties": dag["ties"], "dropped_for_cycle": dag["dropped_for_cycle"],
           "metrics": {"overall": metrics["overall"], "by_category": metrics["by_category"], "summary": summary(metrics["overall"])}}
    (OUT / name / "dag.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    s = out["metrics"]["summary"]
    print(f"{name}: {s['nodes']} nodes, {s['edges']} edges, {s['roots']} roots, {s['leaves']} leaves, depth {s['max_depth']}, "
          f"{s['bits_per_descent']} bits/descent, AUC {s['auc']}, effective leaves {s['effective_leaves']}; "
          f"citations {n_cit[1]}/{n_cit[0]}; ${out['run']['cost_usd']}, {out['run']['wall_seconds']} s", flush=True)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("names", nargs="+")
    ap.add_argument("--provider", default="deepseek", choices=sorted(PROVIDERS))
    ap.add_argument("--model", default="", help="default: deepseek-flash (deepseek) or claude-haiku-5-5 (anthropic)")
    ap.add_argument("--effort", default="high", help="anthropic only")
    ap.add_argument("--k", type=int, default=6)
    ap.add_argument("--orders", type=int, default=5, help="deepseek: random option orders averaged per term type")
    ap.add_argument("--min-p", type=float, default=0.01)
    ap.add_argument("--temperature", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    for n in a.names:
        run(n, a.provider, a.model, a.effort, a.k, a.workers, a.orders, a.min_p, a.temperature, a.seed)


if __name__ == "__main__":
    main()
