# Payload for Task C (classification by descent along the type tree of Tasks A and B) on the cluster.
# Not submitted by any script: launch it by hand once the run is approved.
#
#   bash scripts/hpc_sync.sh code runs keys      # code, the Task A/B outputs, and the API key lines
#   bash scripts/submit_run.sh --tag task_c_pilot --h-rt 2:00:00 --tmem 4G \
#        --pull runs/v2/classification/task_c_pilot \
#        --cmd 'TASK_C_TAG=task_c_pilot TASK_C_PER_SOURCE=20 TASK_C_MAX_COST=30 bash scripts/_task_c.sh'
#
# The job runs in $HPC_RUN_HOME, so the data are the cluster's own: the shards are read from
# data/dlt_corpus/raw under $HPC_RUN_HOME (TAXONOMY_DATA overrides that directory), the items are
# enumerated there into data/dlt_corpus/items_full, and the results are written to
# runs/$TAXONOMY_RUN/classification/<tag>/. Nothing is read from the laptop.
#
# Environment (default in brackets):
#   TASK_C_TEXT_MODE [full]        full | excerpt
#   TASK_C_TAG [task_c_<mode>]            output folder under runs/<run>/classification/
#   TASK_C_SOURCES [paper patent tweet]   sources to classify
#   TASK_C_PER_SOURCE [20]         items per source; 0 = all
#   TASK_C_MAX_COST [30]           stop when the list-price estimate reaches this many USD
#   TASK_C_WORKERS [8]             requests in parallel
#   TASK_C_BATCH [1]               items per fixed cache group
#   TASK_C_EFFORT [low]            low | medium | high
#   TASK_C_CONTEXT [both]          cached system blocks: both | corpus | catalogue | none
#   TASK_C_ENUMERATE [1]           1 = enumerate the items when a source file is missing
#   TASK_C_TEST [1]                1 = run tests/test_task_c.py before classifying

RAW_DIR="$(python3 -c 'from taxonomy.classification.task_c_items import RAW; print(RAW)')"
MODE="${TASK_C_TEXT_MODE:-full}"
case "$MODE" in full|excerpt) ;; *) echo 'Expected TASK_C_TEXT_MODE=full or excerpt'; exit 2;; esac
ITEMS_DIR="$(python3 -c 'import sys; from taxonomy.classification.task_c import items_dir, OUT; print(items_dir(sys.argv[1]), OUT)' "$MODE")"
SOURCES="${TASK_C_SOURCES:-paper patent tweet}"
TAG="${TASK_C_TAG:-task_c_$MODE}"
echo "run home: $PWD"
echo "shards:   $RAW_DIR ($(ls "$RAW_DIR" | wc -l | tr -d ' ') files)"
echo "items:    ${ITEMS_DIR% *}"
echo "results:  ${ITEMS_DIR#* }/$TAG"
echo "sources:  $SOURCES"

missing=0
for s in $SOURCES; do [ -f "${ITEMS_DIR% *}/$s.jsonl" ] || missing=1; done
if [ "$missing" -eq 1 ]; then
  if [ "${TASK_C_ENUMERATE:-1}" != "1" ]; then
    echo "no item file for every source in ${ITEMS_DIR% *} and TASK_C_ENUMERATE is not 1"; exit 2
  fi
  # the items are built from the shards of this machine, once
  python3 scripts/classify.py task_c_items --text-mode "$MODE" --sources $SOURCES
fi

if [ "${TASK_C_TEST:-1}" = "1" ]; then
  python3 tests/test_task_c.py || { echo "the offline checks failed; Task C not started"; exit 3; }
fi

rc=0
python3 scripts/classify.py task_c --text-mode "$MODE" --tag "$TAG" --sources $SOURCES \
  --per-source "${TASK_C_PER_SOURCE:-20}" --max-cost "${TASK_C_MAX_COST:-30}" \
  --workers "${TASK_C_WORKERS:-8}" --batch "${TASK_C_BATCH:-1}" \
  --effort "${TASK_C_EFFORT:-low}" --context "${TASK_C_CONTEXT:-both}" || rc=$?
if [ "$rc" -eq 3 ]; then
  # the cost cap stopped the run: its outputs are complete as far as it went and the journal lets it resume
  echo "Task C stopped at the cost cap (TASK_C_MAX_COST); summary.json has \"complete\": false."
  echo "Resume with the same command and a higher cap or with TASK_C_PER_SOURCE=0 for the full set."
  exit 0
fi
exit "$rc"
