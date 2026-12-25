#!/usr/bin/env bash
# Move code, run inputs, data and results between this checkout and the cluster, over
# the shared ControlMaster (one rsync at a time; never run two of these in parallel).
#
#   bash scripts/hpc-common.sh open        # once: seed the SSH master
#   bash scripts/hpc_sync.sh code          # taxonomy/, scripts/, requirements.txt, the corpus text
#   bash scripts/hpc_sync.sh runs [v2]     # runs/<run>/ (inputs a job reads: catalogue, DAG, tags)
#   bash scripts/hpc_sync.sh data [--raw]  # data/dlt_corpus/sample*.jsonl (--raw: the raw shards too)
#   bash scripts/hpc_sync.sh env [--gpu]   # create/refresh the cluster venv from requirements.txt (--gpu: + requirements-gpu.txt)
#   bash scripts/hpc_sync.sh keys          # copy ONLY the API key lines of .env to the cluster (.env, mode 600)
#   bash scripts/hpc_sync.sh pull runs/v2/evolution/iter_03 [more paths]   # results back into place
#   bash scripts/hpc_sync.sh status        # qstat + the newest experiments/ folders
#
# Several steps can be chained: `bash scripts/hpc_sync.sh code runs data`.
# Everything lands under $HPC_RUN_HOME, where jobs run. Pushes never delete remote files,
# and `runs` uses --update, so a result that is newer on the cluster is not overwritten.
# code / runs / data never send .env. An API-calling job needs the keys on the cluster:
# `keys` copies the ANTHROPIC_API_KEY, DEEPSEEK_API_KEY and MODELFLARE_API_KEY lines, and nothing
# else, to $HPC_RUN_HOME/.env (mode 600); run it only if you want the keys stored there.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=./hpc-common.sh
source "$SCRIPT_DIR/hpc-common.sh"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REMOTE="$SSH_TARGET:$HPC_RUN_HOME"

[[ $# -ge 1 ]] || { sed -n '2,20p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 2; }

push_code(){
  remote_ssh "mkdir -p '$HPC_RUN_HOME'"
  ( cd "$ROOT_DIR" && git ls-files -z -c -o --exclude-standard -- \
        taxonomy scripts tests requirements.txt requirements-gpu.txt setup_repo.sh .env.example README.md runs/README.md \
        sources/context/taxonomy_corpus.txt \
      | perl -0 -ne 'chomp; print "$_\0" if -f $_' \
      | rsync -az --from0 --files-from=- -e "$SSH_CMD" "$ROOT_DIR/" "$REMOTE/" )
  echo "code -> $REMOTE"
}

push_runs(){ # $1 = run name
  local run="$1"
  [[ -d "$ROOT_DIR/runs/$run" ]] || { echo "hpc_sync: runs/$run does not exist locally" >&2; exit 1; }
  remote_ssh "mkdir -p '$HPC_RUN_HOME/runs/$run'"
  rsync -az --update --exclude '*.pkl' --exclude '.DS_Store' -e "$SSH_CMD" "$ROOT_DIR/runs/$run/" "$REMOTE/runs/$run/"
  echo "runs/$run -> $REMOTE/runs/$run"
}

push_data(){ # $1 = 1 to include raw shards
  remote_ssh "mkdir -p '$HPC_RUN_HOME/data/dlt_corpus'"
  if [[ "$1" -eq 1 ]]; then
    rsync -az --partial --exclude '.DS_Store' -e "$SSH_CMD" "$ROOT_DIR/data/dlt_corpus/" "$REMOTE/data/dlt_corpus/"
  else
    rsync -az --exclude '.DS_Store' --include 'sample*.jsonl' --exclude '*' -e "$SSH_CMD" \
      "$ROOT_DIR/data/dlt_corpus/" "$REMOTE/data/dlt_corpus/"
  fi
  echo "data/dlt_corpus -> $REMOTE/data/dlt_corpus"
}

remote_env(){ # $1 = 1 to add the GPU stack
  # --only-binary: take the newest release that ships a wheel for the cluster's glibc
  # instead of compiling a newer one from source on the login node.
  # --no-cache-dir: pip's cache would go to the home directory, whose quota is small.
  local extra=""; [[ "$1" -eq 1 ]] && extra="-r requirements-gpu.txt"
  remote_ssh "set -e; cd '$HPC_RUN_HOME'; source '$HPC_PYTHON_SOURCE'; \
    [ -d venv ] || python3 -m venv venv; \
    venv/bin/python -m pip install --quiet --no-cache-dir --upgrade pip; \
    venv/bin/python -m pip install --quiet --no-cache-dir --only-binary=:all: -r requirements.txt $extra; \
    PYTHONPATH=\$PWD venv/bin/python -c 'import sys, taxonomy.settings as s, anthropic, numpy, pandas, pyarrow, sklearn, scipy; \
print(\"venv ok: python\", sys.version.split()[0], \"numpy\", numpy.__version__, \"pandas\", pandas.__version__, \"pyarrow\", pyarrow.__version__, \"sklearn\", sklearn.__version__, \"anthropic\", anthropic.__version__)'"
}

push_keys(){
  local n; n=$(grep -c -E '^(ANTHROPIC_API_KEY|DEEPSEEK_API_KEY|MODELFLARE_API_KEY)=.+' "$ENV_FILE" || true)
  [[ "$n" -ge 1 ]] || { echo "hpc_sync: no ANTHROPIC_API_KEY / DEEPSEEK_API_KEY / MODELFLARE_API_KEY set in $ENV_FILE" >&2; exit 1; }
  grep -E '^(ANTHROPIC_API_KEY|DEEPSEEK_API_KEY|MODELFLARE_API_KEY)=.+' "$ENV_FILE" \
    | remote_ssh "mkdir -p '$HPC_RUN_HOME' && umask 077 && cat > '$HPC_RUN_HOME/.env' && chmod 600 '$HPC_RUN_HOME/.env' && ls -l '$HPC_RUN_HOME/.env' | cut -d' ' -f1,3"
  echo "$n API key line(s) -> $REMOTE/.env (values not shown)"
}

pull_paths(){
  local p
  for p in "$@"; do
    p="${p%/}"
    [[ -z "$p" || "$p" == /* || "$p" == *..* ]] && { echo "hpc_sync: skip '$p' (give repo-relative paths)" >&2; continue; }
    mkdir -p "$ROOT_DIR/$(dirname "$p")"
    rsync -az -e "$SSH_CMD" "$REMOTE/$p" "$ROOT_DIR/$(dirname "$p")/"
    echo "pulled $p"
  done
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    code) push_code; shift;;
    runs) shift; if [[ $# -gt 0 && "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ && -d "$ROOT_DIR/runs/$1" ]]; then push_runs "$1"; shift; else push_runs "${TAXONOMY_RUN:-v2}"; fi;;
    data) shift; if [[ "${1:-}" == "--raw" ]]; then push_data 1; shift; else push_data 0; fi;;
    env) shift; if [[ "${1:-}" == "--gpu" ]]; then remote_env 1; shift; else remote_env 0; fi;;
    keys) push_keys; shift;;
    pull) shift; [[ $# -ge 1 ]] || { echo "hpc_sync: pull needs at least one repo-relative path" >&2; exit 2; }; pull_paths "$@"; break;;
    status) remote_ssh "qstat 2>/dev/null | head -30; echo '--- newest experiments'; ls -1dt '$HPC_RUN_HOME'/experiments/*/ 2>/dev/null | head -8"; shift;;
    *) echo "hpc_sync: unknown step '$1' (code | runs [run] | data [--raw] | env [--gpu] | keys | pull <path>... | status)" >&2; exit 2;;
  esac
done
