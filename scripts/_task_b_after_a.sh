# Payload for Task B submitted behind a Task A job:
#   bash scripts/submit_run.sh --tag taskB --after <Task A job id> --h-rt 16:00:00 --pull runs/v2/establishment \
#        --script scripts/_task_b_after_a.sh
# `qsub -hold_jid` releases this job whatever became of Task A, so the catalogue is checked first:
# it must come from a complete DeepSeek run of the model below. Without the check a failed Task A
# would leave the previous catalogue in place and this job would pay for a hierarchy over it.
# Then Task B runs on the same model: 32 parallel requests behind two cache warm-up calls, started
# only when the account balance covers the estimated cost (--balance-wait: hours to wait for a
# top-up) and DeepSeek's off-peak hours have begun (--off-peak: half price).
MODEL="${TASK_B_MODEL:-deepseek-v4-pro}"
python3 - "$MODEL" <<'PY'
import json, sys
from taxonomy.establishment.term_types import JSON_OUT
d = json.loads(JSON_OUT.read_text(encoding="utf-8"))
r, n = d.get("run", {}), len(d.get("term_types", []))
print(f"catalogue {JSON_OUT}: {n} types; provider {r.get('provider')}, model {r.get('model')}, "
      f"stop_reason {r.get('stop_reason')}, truncated {bool(d.get('truncated'))}, "
      f"skipped records {d.get('skipped_records', 0)}, written {r.get('timestamp')}")
why = [w for w, bad in (("it is not a DeepSeek run", r.get("provider") != "deepseek"),
                        (f"its model is not {sys.argv[1]}", r.get("model") != sys.argv[1]),
                        ("the answer did not end normally", r.get("stop_reason") != "stop"),
                        ("the answer is cut off", bool(d.get("truncated"))),
                        ("it holds no types", n == 0)) if bad]
if why:
    sys.exit("Task B not started: " + "; ".join(why))
PY
python3 scripts/establish.py is_a --provider deepseek --model "$MODEL" --workers 32 --balance-wait 8 --off-peak
