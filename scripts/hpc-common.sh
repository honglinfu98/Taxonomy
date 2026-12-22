#!/usr/bin/env bash
# Shared SSH/ControlMaster helper for the UCL HPC (SGE) automation.
#
# Sourced by submit_run.sh, watch_runs.sh and hpc_sync.sh. Reads the HPC_* settings
# from the gitignored `.env` at the repo root (copy `.env.example` -> `.env`). Only
# the HPC_* keys are read, so the API keys in `.env` never enter this shell.
#
# It builds ONE multiplexed SSH connection (ProxyJump + ControlMaster) and exposes
# `remote_ssh`. Open the master once with `bash scripts/hpc-common.sh open`; every
# later cluster touch reuses that one socket -- this is the anti-SSH-saturation
# guarantee. NEVER fan out parallel ssh.
#
# The control socket lives in ~/.ssh/sockets/%r@%h-%p, outside the repo: ssh cannot
# take a ControlPath with a space in it, and the same pattern in ~/.ssh/config lets a
# master opened by hand (`ssh peacock`) serve these scripts too.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "Missing $ENV_FILE — run: cp '$ROOT_DIR/.env.example' '$ROOT_DIR/.env'  (then edit it)" >&2
  exit 1
fi

# Read KEY=value for the HPC_* keys only (optional quotes and spaces around '=' allowed).
# A value already set in the environment wins.
_env_get(){ sed -n -E "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$ENV_FILE" | tail -n 1 \
              | sed -E "s/[[:space:]]+#.*$//; s/^\"(.*)\"$/\1/; s/^'(.*)'$/\1/"; }
for _k in HPC_USER HPC_GATEWAY HPC_LOGIN HPC_REMOTE_PROJECT HPC_RUN_HOME HPC_AUTH_MODE HPC_KEY \
          HPC_CONTROL_PERSIST HPC_CONTROL_DIR HPC_PYTHON_SOURCE; do
  if [[ -z "${!_k:-}" ]]; then _v="$(_env_get "$_k")"; [[ -n "$_v" ]] && printf -v "$_k" '%s' "$_v"; fi
done
unset _k _v

: "${HPC_USER:?Set HPC_USER in .env}"
: "${HPC_GATEWAY:?Set HPC_GATEWAY in .env}"
: "${HPC_LOGIN:?Set HPC_LOGIN in .env}"
: "${HPC_REMOTE_PROJECT:?Set HPC_REMOTE_PROJECT in .env (absolute cluster path of the code, e.g. /home/<user>/taxonomy)}"
: "${HPC_RUN_HOME:?Set HPC_RUN_HOME in .env (absolute cluster path where jobs run and write experiments/ + .last_<tag>_base)}"
: "${HPC_CONTROL_PERSIST:=12h}"
: "${HPC_AUTH_MODE:=auto}"
: "${HPC_PYTHON_SOURCE:=/share/apps/source_files/python/python-3.11.9.source}"

SSH_TARGET="$HPC_USER@$HPC_LOGIN"
SSH_PROXY="$HPC_USER@$HPC_GATEWAY"
CONTROL_DIR="${HPC_CONTROL_DIR:-$HOME/.ssh/sockets}"
if [[ "$CONTROL_DIR" =~ [[:space:]] ]]; then
  echo "HPC_CONTROL_DIR ($CONTROL_DIR) contains a space; ssh cannot use it as a ControlPath" >&2; exit 1
fi
CONTROL_PATH="$CONTROL_DIR/%r@%h-%p"
mkdir -p "$CONTROL_DIR"; chmod 700 "$CONTROL_DIR"

COMMON_SSH_OPTS=(
  -o "ProxyJump=$SSH_PROXY"
  -o "ControlMaster=auto"
  -o "ControlPath=$CONTROL_PATH"
  -o "ControlPersist=$HPC_CONTROL_PERSIST"
  -o "ServerAliveInterval=60"
  -o "ServerAliveCountMax=10"
)
case "$HPC_AUTH_MODE" in
  key)      : "${HPC_KEY:?Set HPC_KEY in .env when HPC_AUTH_MODE=key}"
            SSH_OPTS=("${COMMON_SSH_OPTS[@]}" -o "IdentitiesOnly=yes" -i "${HPC_KEY/#\~/$HOME}") ;;
  password) SSH_OPTS=("${COMMON_SSH_OPTS[@]}" -o "PreferredAuthentications=password,keyboard-interactive" -o "PubkeyAuthentication=no") ;;
  auto)     SSH_OPTS=("${COMMON_SSH_OPTS[@]}") ;;      # whatever ~/.ssh/config and the agent offer, then password
  *)        echo "HPC_AUTH_MODE must be auto, key or password (got '$HPC_AUTH_MODE')" >&2; exit 1 ;;
esac
# A single SSH command string for rsync's -e (same multiplexed socket).
SSH_CMD="ssh ${SSH_OPTS[*]}"

remote_ssh() { ssh "${SSH_OPTS[@]}" "$SSH_TARGET" "$@"; }

# `open`  : seed the ControlMaster (one login; creates no remote files)
# `check` : is the master socket alive?
# `close` : tear down the master socket
case "${1:-}" in
  open)   ssh "${SSH_OPTS[@]}" -Nf "$SSH_TARGET" && echo "ControlMaster open to $SSH_TARGET" ;;
  check)  ssh -O check "${SSH_OPTS[@]}" "$SSH_TARGET" ;;
  close)  ssh -O exit  "${SSH_OPTS[@]}" "$SSH_TARGET" 2>/dev/null || true; echo "closed" ;;
esac
