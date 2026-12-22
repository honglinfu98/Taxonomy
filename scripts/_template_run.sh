#!/usr/bin/env bash
#$ -S /bin/bash
#$ -cwd
#$ -j y
#$ -o jobs/logs/
#$ -N tax_TAG
#$ -l h_rt=4:00:00
#$ -l tmem=8G
#$ -l h=!hoots*
#@CPU #$ -l h_vmem=8G
#@GPU #$ -l gpu=true
#@GPUTYPE #$ -l gpu_type=(TYPES)
#@SMP #$ -pe smp SLOTS
#@SMP #$ -R y
set -o pipefail

# Template run: one payload under the marker grammar the watcher reads
# (START ... JOB=, PAYLOAD_START, PAYLOAD_END RC= SECONDS=, DONE STATUS= BASE=). submit_run.sh renders
# this file: it fills TAG / RUN / RUN_HOME / PAYLOAD / PYSRC, sets h_rt and tmem, and
# keeps exactly the #@CPU, #@GPU and #@SMP lines the run asked for.
#   CPU job : tmem + h_vmem (same value).  With -pe smp N both are PER CORE.
#   GPU job : plain gpu=true and no h_vmem (h_vmem breaks PyTorch GPU allocation). Plain
#             gpu=true can land on an 11 GB card; --gpu-type 'a40|l40s' pins 48 GB cards at
#             the price of a longer queue. gpu_type=h100/a100_80 are gated for this account.
#   h=!hoots* : nodes named hoots* do not mount /SAN, where the run home lives.
# The payload is the command given to submit_run.sh, saved next to this script.

RUN_HOME=RUN_HOME
hostname; date
cd "$RUN_HOME" || { echo "RUN_HOME_NOT_VISIBLE $RUN_HOME on $(hostname)"; exit 1; }
source PYSRC 2>/dev/null || true
source venv/bin/activate 2>/dev/null || true
export PYTHONPATH="$PWD" PYTHONUNBUFFERED=1 TQDM_DISABLE=1
export OMP_NUM_THREADS="${NSLOTS:-1}" OPENBLAS_NUM_THREADS="${NSLOTS:-1}" MKL_NUM_THREADS="${NSLOTS:-1}"
export TAXONOMY_RUN=RUN
# Caches go next to the code: the home quota on the cluster is small and often full.
export XDG_CACHE_HOME="$RUN_HOME/.cache" HF_HOME="$RUN_HOME/.cache/huggingface" PIP_CACHE_DIR="$RUN_HOME/.cache/pip"

TAG=TAG
PAYLOAD=PAYLOAD

BASE="experiments/${TAG}_$(date +%Y%m%d_%H%M%S)"; mkdir -p "$BASE"; M="$BASE/master.log"
log(){ echo "$@" | tee -a "$M"; }
echo "$BASE" > "$RUN_HOME/.last_${TAG}_base"
log "START $(date) HOST=$(hostname) JOB=${JOB_ID:-none} SLOTS=${NSLOTS:-1} RUN=$TAXONOMY_RUN PYTHON=$(python3 --version 2>&1)"
if [ -n "${CUDA_VISIBLE_DEVICES:-}" ]; then
  nvidia-smi -i "$CUDA_VISIBLE_DEVICES" --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null | sed 's/^/GPU /' | tee -a "$M"
fi
cp "$PAYLOAD" "$BASE/payload.sh"

log "PAYLOAD_START $(date)"
T0=$(date +%s)
bash "$PAYLOAD" > "$BASE/payload.log" 2>&1
RC=$?
log "PAYLOAD_END $(date) RC=$RC SECONDS=$(( $(date +%s) - T0 ))"
tail -n 20 "$BASE/payload.log" | sed 's/^/  | /' | tee -a "$M"
log "DONE $(date) STATUS=$RC BASE=$BASE"
exit "$RC"
