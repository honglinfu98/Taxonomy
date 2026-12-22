# Payload for Task B (edge establishment by token likelihood) on the cluster. Not submitted by
# any script: launch it by hand once the output of Task A has been looked at.
#   bash scripts/hpc_sync.sh code runs
#   bash scripts/submit_run.sh --tag taskB_edges --h-rt 8:00:00 --tmem 4G \
#        --pull runs/v2/establishment/edges.json,runs/v2/establishment/taxonomy_types.json,runs/v2/establishment/edges.md \
#        --script scripts/_task_b_edges.sh
# Task B reads the corpus and runs/<run>/establishment/types.json, the output of Task A, as its
# context. Its questions follow the taxonomy of that output, one parent type at a time, and each
# edge is weighted by the token likelihood of its statement "One kind of 'Y' is 'X'" (--mode
# choice, the default: the probability of the label of X as the token after the sentence "One
# kind of 'Y' is [", so the weights under one parent sum to 1; --mode each: the probability of
# true for the statement). Every call reads the corpus from the cache, so see the estimate:
#   python scripts/establish.py edges --dry-run
# The check below refuses to start without the types of Task A. The run starts
# only when the DeepSeek balance covers its estimated cost (--balance-wait: hours to wait for a
# top-up) and DeepSeek's off-peak hours have begun (--off-peak: half price).
MODEL="${TASK_B_MODEL:-deepseek-v4-pro}"
python3 - <<'PY'
import json, sys
from taxonomy.establishment.type_nodes import JSON_OUT
if not JSON_OUT.exists():
    sys.exit(f"Task B not started: {JSON_OUT} is missing (run Task A first)")
d = json.loads(JSON_OUT.read_text(encoding="utf-8"))
r, roots, n = d.get("run", {}), d.get("roots", []), len(d.get("types", []))
print(f"Task A output {JSON_OUT}: {len(roots)} root types, {n} types; model {r.get('model')}, stop_reason {r.get('stop_reason')}, "
      f"root types cut off: {r.get('truncated_roots') or 'none'}, written {r.get('timestamp')}")
if n <= len(roots):
    sys.exit("Task B not started: Task A holds no types below its root types")
PY
python3 scripts/establish.py edges --model "$MODEL" --orders 5 --workers 16 --balance-wait 8 --off-peak
