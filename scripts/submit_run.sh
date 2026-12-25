#!/usr/bin/env bash
# Render a job from scripts/_template_run.sh around one command, sync it to the cluster,
# qsub it via the shared ControlMaster, and register the run for the watcher.
#
#   bash scripts/hpc-common.sh open            # once: seed the SSH master
#   bash scripts/hpc_sync.sh code runs         # put the current code and run inputs on the cluster
#   bash scripts/submit_run.sh --tag tag_iter03 --slots 8 --h-rt 2:00:00 \
#        --pull runs/v2/evolution/iter_03 \
#        -- python scripts/classify.py tag --iter 3 --workers 32
#
# The command after `--` (or --cmd "..." or --script file.sh) becomes the payload; it runs
# in $HPC_RUN_HOME with the venv active and TAXONOMY_RUN set (--run, default: the local
# TAXONOMY_RUN or v2). --pull lists repo-relative paths the watcher copies back into
# place when the run ends with STATUS=0.
#
# Resources: default is a CPU job (tmem + h_vmem). --slots N asks for -pe smp N, and then
# --tmem is PER CORE. --gpu asks for plain gpu=true and drops h_vmem; --gpu-type 'a40|l40s'
# also pins the card models (longer queue; gpu_type=h100/a100_80 are gated for this account).
# --after ID[,ID] holds the job until those jobs have ended (qsub -hold_jid), whatever their outcome.
# --host PATTERN replaces the default host rule (h=!hoots*), e.g. 'gonzo-605-5*' to use a node whose
# file cache already holds the venv, or '!(hoots*|gonzo-605-11*)' to avoid a slow one.
# h_rt <= 1:00:00 lands in the fast-return test queue.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./hpc-common.sh
source "$SCRIPT_DIR/hpc-common.sh"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
TEMPLATE="$SCRIPT_DIR/_template_run.sh"

TAG=""; RUN="${TAXONOMY_RUN:-v2}"; HRT="4:00:00"; TMEM="8G"; SLOTS=1; GPU=0; GPU_TYPE=""; DRY=0; SMOKE=0
PULL="-"; CMD=""; SCRIPT=""; AFTER=""; HOST=""; ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag) TAG="$2"; shift 2;;
    --run) RUN="$2"; shift 2;;
    --h-rt) HRT="$2"; shift 2;;
    --tmem) TMEM="$2"; shift 2;;
    --slots) SLOTS="$2"; shift 2;;
    --gpu) GPU=1; shift;;
    --gpu-type) GPU=1; GPU_TYPE="$2"; shift 2;;
    --pull) PULL="$2"; shift 2;;
    --after) AFTER="$2"; shift 2;;
    --host) HOST="$2"; shift 2;;
    --cmd) CMD="$2"; shift 2;;
    --script) SCRIPT="$2"; shift 2;;
    --template) TEMPLATE="$2"; shift 2;;
    --smoke) SMOKE=1; shift;;
    --dry-run) DRY=1; shift;;
    --) shift; ARGS=("$@"); break;;
    *) echo "unknown arg: $1" >&2; exit 2;;
  esac
done

if [[ "$SMOKE" -eq 1 ]]; then
  # A throwaway job (~1 minute, test queue): checks the venv, the package import and the
  # outbound connections a compute node has, so submit -> watch -> email can be tested end to end.
  TAG="${TAG:-smoke}"; HRT="0:10:00"; TMEM="2G"
  CMD='python3 -c "import taxonomy.settings as s, sys; print(\"import ok: run\", s.RUN, \"python\", sys.version.split()[0])"
for u in https://api.anthropic.com https://api.deepseek.com https://huggingface.co https://modelflare.dev; do
  printf "outbound %s -> HTTP %s\n" "$u" "$(curl -s -m 10 -o /dev/null -w "%{http_code}" "$u" || echo fail)"
done
[ -f .env ] && echo ".env present on the cluster" || echo "no .env on the cluster (API-calling jobs need one)"
sleep 20
echo "smoke payload finished"'
fi

usage="usage: submit_run.sh --tag T [--run v2] [--slots N] [--gpu] [--gpu-type 'a40|l40s'] [--h-rt H:M:S] [--tmem 8G] [--pull path[,path]] [--after JOBID] [--host PATTERN] [--dry-run] (-- command... | --cmd '...' | --script file.sh | --smoke)"
[[ -z "$TAG" ]] && { echo "$usage" >&2; exit 2; }
[[ "$TAG" =~ ^[A-Za-z0-9_.-]+$ ]] || { echo "submit_run: --tag may hold letters, digits, '_', '.', '-' only" >&2; exit 2; }
[[ "$RUN" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || { echo "submit_run: bad --run '$RUN'" >&2; exit 2; }
[[ "$SLOTS" =~ ^[0-9]+$ && "$SLOTS" -ge 1 ]] || { echo "submit_run: --slots must be a positive integer" >&2; exit 2; }
[[ "$HRT" =~ ^[0-9]+:[0-9]{1,2}:[0-9]{1,2}$ ]] || { echo "submit_run: --h-rt must look like 4:00:00" >&2; exit 2; }
[[ -z "$GPU_TYPE" || "$GPU_TYPE" =~ ^[A-Za-z0-9_|]+$ ]] || { echo "submit_run: --gpu-type takes card models joined by '|', e.g. 'a40|l40s'" >&2; exit 2; }
[[ "$TMEM" =~ ^[0-9]+(\.[0-9]+)?[GM]$ ]] || { echo "submit_run: --tmem must look like 8G" >&2; exit 2; }
n_src=0; [[ ${#ARGS[@]} -gt 0 ]] && n_src=$((n_src+1)); [[ -n "$CMD" ]] && n_src=$((n_src+1)); [[ -n "$SCRIPT" ]] && n_src=$((n_src+1))
[[ "$n_src" -eq 1 ]] || { echo "submit_run: give exactly one payload. $usage" >&2; exit 2; }
[[ -z "$HOST" || "$HOST" =~ ^[A-Za-z0-9_.*|!()-]+$ ]] || { echo "submit_run: --host takes an SGE host pattern such as 'gonzo-605-5*' or '!hoots*'" >&2; exit 2; }
[[ -z "$AFTER" || "$AFTER" =~ ^[0-9]+(,[0-9]+)*$ ]] || { echo "submit_run: --after takes job ids joined by commas" >&2; exit 2; }
[[ "$PULL" == *$'\t'* || "$PULL" == *" "* ]] && { echo "submit_run: --pull paths must not contain spaces or tabs (comma-separated)" >&2; exit 2; }

# --- portable lock (macOS has no flock) ---
LOCK="$ROOT_DIR/.runs/registry.lock.d"
_lock(){ mkdir -p "$ROOT_DIR/.runs"; until mkdir "$LOCK" 2>/dev/null; do sleep 0.3; done; }
_unlock(){ rmdir "$LOCK" 2>/dev/null || true; }
REG="$ROOT_DIR/.runs/registry.tsv"

# refuse duplicate active tag (the watcher finds a run through .last_<tag>_base)
if [[ -f "$REG" ]] && awk -F'\t' -v t="$TAG" '$2==t && $8=="active"{f=1} END{exit !f}' "$REG"; then
  echo "submit_run: tag '$TAG' already has an active run in $REG" >&2; exit 1
fi

NOW=$(date +%s)
STAMP="${TAG}_$(date +%Y%m%d_%H%M%S)"
GEN_DIR="$ROOT_DIR/jobs/gen"; mkdir -p "$GEN_DIR"
GEN_LOCAL="$GEN_DIR/$STAMP.sh"
PAYLOAD_LOCAL="$GEN_DIR/$STAMP.payload.sh"

# Payload: the command, kept in its own file so no quoting passes through sed.
{
  echo "#!/usr/bin/env bash"
  echo "# payload of run $STAMP (TAXONOMY_RUN=$RUN); executed by $STAMP.sh in \$HPC_RUN_HOME"
  echo "set -eo pipefail"
  if [[ -n "$SCRIPT" ]]; then cat "$SCRIPT"
  elif [[ -n "$CMD" ]]; then printf '%s\n' "$CMD"
  else printf '%q ' "${ARGS[@]}"; echo
  fi
} > "$PAYLOAD_LOCAL"

# Render: tag, run, paths, resources; keep only the resource lines this run asked for.
keep_cpu='/^#@CPU /d'; keep_gpu='/^#@GPU /d'; keep_smp='/^#@SMP /d'; keep_type='/^#@GPUTYPE /d'
host_rule='s/^$//'; [[ -n "$HOST" ]] && host_rule="s~^#\\\$ -l h=.*~#\$ -l h=${HOST}~"
[[ -n "$GPU_TYPE" ]] && keep_type="s~^#@GPUTYPE (.*)\(TYPES\)~\1(${GPU_TYPE})~"
[[ "$GPU" -eq 1 ]] && keep_gpu='s/^#@GPU //' || keep_cpu='s/^#@CPU //'
[[ "$SLOTS" -gt 1 ]] && keep_smp='s/^#@SMP //'
sed -E \
  -e "$keep_cpu" -e "$keep_gpu" -e "$keep_smp" -e "$keep_type" \
  -e "$host_rule" \
  -e "s/^#\\\$ -N .*/#\$ -N tax_${TAG}/" \
  -e "s/^#\\\$ -l h_rt=.*/#\$ -l h_rt=${HRT}/" \
  -e "s/^#\\\$ -l tmem=.*/#\$ -l tmem=${TMEM}/" \
  -e "s/^#\\\$ -l h_vmem=.*/#\$ -l h_vmem=${TMEM}/" \
  -e "s/^#\\\$ -pe smp .*/#\$ -pe smp ${SLOTS}/" \
  -e "s|^RUN_HOME=.*|RUN_HOME=${HPC_RUN_HOME}|" \
  -e "s|^source PYSRC |source ${HPC_PYTHON_SOURCE} |" \
  -e "s/^export TAXONOMY_RUN=.*/export TAXONOMY_RUN=${RUN}/" \
  -e "s/^TAG=.*/TAG=${TAG}/" \
  -e "s|^PAYLOAD=.*|PAYLOAD=jobs/gen/${STAMP}.payload.sh|" \
  "$TEMPLATE" > "$GEN_LOCAL"
echo "rendered -> $GEN_LOCAL"
echo "payload  -> $PAYLOAD_LOCAL"

EXPECT_GLOB="$HPC_RUN_HOME/experiments/${TAG}_*"
if [[ "$DRY" -eq 1 ]]; then
  echo "--- DRY RUN: would sync + qsub the above, and register:"
  printf 'run_id=%s\ttag=%s\trun=%s\tsubmit=%s\texpect=%s\tpull=%s\n' "${TAG}_${NOW}" "$TAG" "$RUN" "$NOW" "$EXPECT_GLOB" "$PULL"
  echo "--- directives:"; grep -E '^#\$ ' "$GEN_LOCAL"
  echo "--- payload:"; tail -n +4 "$PAYLOAD_LOCAL"
  exit 0
fi

# Sync the job script and its payload (cheap; over the master socket), then submit.
remote_ssh "mkdir -p '$HPC_REMOTE_PROJECT/jobs/gen' '$HPC_REMOTE_PROJECT/jobs/logs' '$HPC_RUN_HOME/experiments'"
rsync -az -e "$SSH_CMD" "$GEN_LOCAL" "$PAYLOAD_LOCAL" "$SSH_TARGET:$HPC_REMOTE_PROJECT/jobs/gen/"

HOLD=""; [[ -n "$AFTER" ]] && HOLD="-hold_jid $AFTER"
OUT=$(remote_ssh "cd '$HPC_REMOTE_PROJECT' && qsub $HOLD 'jobs/gen/$STAMP.sh'")
echo "$OUT"
JOBID=$(printf '%s' "$OUT" | grep -oE 'Your job [0-9]+' | grep -oE '[0-9]+' | head -1)
[[ -z "$JOBID" ]] && { echo "submit_run: could not parse job id from qsub output" >&2; exit 1; }

_lock
[[ -f "$REG" ]] || printf 'run_id\ttag\tjobid\trun\tsubmit_epoch\texpected_base_glob\tresolved_base\tstate\trc\tnotified\tpull\n' > "$REG"
# Use "-" for empty fields (resolved_base, rc, pull): a tab is IFS-whitespace,
# so consecutive tabs would collapse in `read` and misalign every column.
printf '%s\t%s\t%s\t%s\t%s\t%s\t-\tactive\t-\t0\t%s\n' "${TAG}_${NOW}" "$TAG" "$JOBID" "$RUN" "$NOW" "$EXPECT_GLOB" "$PULL" >> "$REG"
_unlock
echo "registered run ${TAG}_${NOW} (job $JOBID). Start/keep the watcher running: bash scripts/watch_runs.sh"
