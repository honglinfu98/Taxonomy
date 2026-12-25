#!/usr/bin/env bash
# Release the held ten-paper pilot without putting the credential in a job script or command history.
set +x
set -eo pipefail
source "$(dirname "$0")/hpc-common.sh"
[[ "$HPC_LOGIN" == peacock.cs.ucl.ac.uk ]] || exit 1
d=/SAN/medic/TFOW/taxonomy/experiments/astra10_1224
remote_ssh "qstat | grep -Eq '^ *8099859 .* hqw ' && cd '$d' && test ! -e .pilot-key" || { printf 'Check job hold and key file before proceeding.\n' >&2; exit 1; }
if [[ -n ${TASK_C_ASTRA_KEY:-} ]]; then
  key=$TASK_C_ASTRA_KEY
elif [[ -t 0 ]]; then
  read -rs -p 'Modelflare Astra key (hidden): ' key
  printf '\n' >&2
elif command -v osascript >/dev/null; then
  key=$(osascript -e 'text returned of (display dialog "Modelflare API key for HPC job 8099859" default answer "" with hidden answer buttons {"Cancel", "Release job"} default button "Release job" cancel button "Cancel")')
else
  printf 'Run this script in an interactive terminal or set TASK_C_ASTRA_KEY.\n' >&2
  exit 1
fi
[[ $key == modelflare-* && $key != *[[:space:]]* ]] || { printf 'Invalid key format.\n' >&2; exit 1; }
printf '%s\n' "$key" | remote_ssh "cd '$d' && umask 077 && set -C && cat > .pilot-key && test -s .pilot-key && qrls 8099859 && qstat | grep 8099859"
unset key
