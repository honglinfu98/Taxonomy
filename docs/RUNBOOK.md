# Code map & runbook

The repository **is** the framework: the package `taxonomy/` sits at the repo root,
importable once the root is on `PYTHONPATH` (run `./setup_repo.sh` locally, or
`export PYTHONPATH=$PWD`). Entry-point CLIs live in `scripts/`; each dispatches to a module,
so `python scripts/classify.py tag` and `python -m taxonomy.classification.tag` are the same
command. Results go to `runs/{run}/`, where `{run}` is `TAXONOMY_RUN` (default `v2`).

## What the cluster speeds up

Most stages of this pipeline spend their time waiting for an LLM API (Anthropic, DeepSeek).
Their speed is set by the number of parallel requests (`--workers`) and the provider's rate
limit, so a compute node finishes them no sooner than a laptop running the same `--workers`.
The cluster helps in three ways:

- **Unattended runs.** A job keeps going when the Mac sleeps, and the watcher emails on completion.
- **Independent jobs side by side.** Several batches, runs or ablations at once, one job each,
  as far as the API rate limit allows.
- **Local compute.** CPU cores for the supervised baselines, sampling over the DLT-Corpus
  shards and the retrieval benchmark (`--slots N`), and GPUs for anything run on local models
  (text embeddings, clustering, an in-house classifier, an open-weight LLM) (`--gpu`).

## Cluster access
- Host: `<user>@peacock.cs.ucl.ac.uk` (UCL CS HPC, SGE scheduler), through the gateway
  `tails.cs.ucl.ac.uk`. The login node is for syncing and submitting only.
- Connection settings are the `HPC_*` keys of `.env` (see `.env.example`). The scripts read
  only those keys from `.env`; the API keys never enter the shell that runs ssh or rsync.
- SSH multiplexing uses a single ControlMaster in `~/.ssh/sockets/%r@%h-%p`
  (`bash scripts/hpc-common.sh open | check | close`). With the same `ControlPath` in
  `~/.ssh/config`, a master opened by hand (`ssh peacock`) serves the scripts too. Never run
  two heavy SSH sessions over it. If the Mac sleeps the master can die: run `open` again.
- Env on the cluster: `source /share/apps/source_files/python/python-3.11.9.source; source venv/bin/activate`
  (created by `bash scripts/hpc_sync.sh env`).
- **GPU note:** `gpu_type=h100` / `a100_80` are gated for this account, so jobs asking for them
  queue forever. `submit_run.sh --gpu` asks for plain `-l gpu=true`, which can land on an 11 GB
  card (the check of 2026-12-18 got a GTX 1080 Ti). For a model that needs more memory pin the
  48 GB cards with `--gpu-type 'a40|l40s'` and expect a longer queue. For a small model,
  `--gpu-type 'gtx1080ti|rtx2080ti' --tmem 12G` starts at once in practice: those cards are
  rarely taken, but their nodes often have under 16 GB of unreserved memory, so a 16G request
  can wait while slots are free (seen on 2026-12-19; `qhost -F gpu_type,tmem -q` shows both).
- **Storage:** this project lives in the TFOW project store, `/SAN/medic/TFOW/taxonomy`
  (`HPC_RUN_HOME` and `HPC_REMOTE_PROJECT` in `.env`): code, `venv/`, `runs/`, `data/`,
  `experiments/`, `jobs/` and the caches (`.cache/`, set by the job template). The home
  directory (50 GB quota, shared with the other projects in it) was full on 2026-12-19. When a
  quota is full, `mkdir` still works but file writes fail with `Disk quota exceeded`, and
  `rsync` reports only `connection unexpectedly closed`; check with `quota -s` on the login node.
- Nodes named `hoots*` do not mount `/SAN`. The job template excludes them (`#$ -l h=!hoots*`)
  and exits with `RUN_HOME_NOT_VISIBLE` if the folder is missing all the same.

## Deploy
```bash
cp .env.example .env                    # fill HPC_* (and SMTP_* for email)
bash scripts/hpc-common.sh open         # seed the ControlMaster
bash scripts/hpc_sync.sh code runs      # code + runs/<run>/ inputs -> $HPC_RUN_HOME
bash scripts/hpc_sync.sh env            # venv from requirements.txt on the login node
bash scripts/hpc_sync.sh env --gpu      # the same plus requirements-gpu.txt (torch 2.6.0 cu124, sentence-transformers)
bash scripts/hpc_sync.sh data           # data/dlt_corpus/sample*.jsonl (add --raw for the 3.3 GB shards)
bash scripts/hpc_sync.sh keys           # only if API-calling jobs run there: the two API key lines -> .env (mode 600)
```
`code`, `runs` and `data` never send `.env`. A job that calls an LLM API needs the keys on the
cluster: `keys` copies the `ANTHROPIC_API_KEY` and `DEEPSEEK_API_KEY` lines, and nothing else,
to `$HPC_RUN_HOME/.env`; run it again after rotating a key. Compute nodes reach
`api.anthropic.com`, `api.deepseek.com` and `huggingface.co` over HTTPS (smoke run of
2026-12-18 on `burns-609-78`); the smoke run below repeats that check.

## Run scripts (`scripts/`)
- `submit_run.sh`: renders a job from `_template_run.sh` around one command (the payload),
  syncs it, `qsub`s it and registers it in `.runs/registry.tsv` (gitignored).
- `_template_run.sh`: the SGE job. It activates the venv, sets `TAXONOMY_RUN`, runs the payload
  with its output in `experiments/<tag>_<time>/payload.log`, and writes the markers the watcher
  reads to `master.log`: `START ... JOB=`, `PAYLOAD_START`, `PAYLOAD_END RC= SECONDS=`,
  `DONE STATUS= BASE=`.
- `watch_runs.sh`: one ssh per cycle. Detects DONE / FAILED / CRASHED, pulls `master.log`,
  `payload.log` and `payload.sh` into `outputs/runs/<run_id>/`, pulls the run's `--pull` paths
  into place when STATUS=0, and emails once.
- `hpc_sync.sh`: code, run inputs and data to the cluster; results back (`pull`); `status`.
- `notify_email.py`: the emailer (`--test` sends a canned message, `--dry-run` prints it).
- Check payloads: `--smoke` (venv, import, outbound HTTPS), `_api_check.sh` (one minimal request
  to Claude and to DeepSeek with the cluster keys), `_gpu_check.sh` (torch sees the card and a
  sentence-transformers model encodes on it).

```bash
# smoke test (~1 minute, test queue): venv, import, outbound HTTPS from a compute node
bash scripts/submit_run.sh --smoke
bash scripts/watch_runs.sh --exit-when-empty
# the API keys work from a compute node (two requests of a few tokens)
bash scripts/submit_run.sh --tag api_check --h-rt 0:10:00 --tmem 2G --script scripts/_api_check.sh

# tag iteration 3 with 32 parallel requests on 4 cores, results pulled back when done
bash scripts/hpc_sync.sh code runs data
bash scripts/submit_run.sh --tag tag_iter03 --slots 4 --tmem 2G --h-rt 2:00:00 \
     --pull runs/v2/evolution/iter_03 \
     -- python scripts/classify.py tag --iter 3 --workers 32

# the supervised baseline of the tagging evaluation on 8 cores (the run needs tagged iterations)
bash scripts/submit_run.sh --tag eval_sup --slots 8 --tmem 2G --h-rt 1:00:00 \
     --pull runs/v2/evaluation \
     -- python scripts/evaluate.py tagging --systems supervised --runs 3

# Task A (types, root types included) on Claude Fable 5.2. Step 1 writes the corpus to the cache
# (about $13.2 for 828K tokens); every later call reads it.
bash scripts/hpc_sync.sh code
bash scripts/submit_run.sh --tag taskA_types_fable52 --h-rt 6:00:00 --tmem 4G \
     --pull runs/v2/establishment/types.json,runs/v2/establishment/types.verification.json \
     -- python scripts/establish.py types --model claude-fable-5-2 --roots-effort high --effort medium --workers 2
# Task B (the is-a edges of Task A's taxonomy, weighted by the token likelihood of
# "One kind of 'Y' is 'X'") on DeepSeek, launched by hand once types.json has been looked at. Its
# context is the corpus and that file, and it asks one question per parent type, so every call
# reads about 619K cached tokens (`python scripts/establish.py edges --dry-run` prints the
# estimate). The default form reads the token after the sentence "One kind of 'Y' is [", and the
# weights under one parent sum to 1; `--mode each` gives every edge its own weight between 0 and
# 1 instead. The payload waits for the balance and for off-peak hours.
bash scripts/hpc_sync.sh code runs
bash scripts/submit_run.sh --tag taskB_edges --h-rt 8:00:00 --tmem 4G \
     --pull runs/v2/establishment/edges.json,runs/v2/establishment/taxonomy_types.json,runs/v2/establishment/edges.md \
     --script scripts/_task_b_edges.sh

# a GPU job (no h_vmem, plain gpu=true): check the GPU stack with a small embedding model
bash scripts/submit_run.sh --tag gpu_check --gpu --tmem 16G --h-rt 0:30:00 --script scripts/_gpu_check.sh
```

Flags of `submit_run.sh`: `--tag` (required; one active run per tag), `--run` (the
`TAXONOMY_RUN` on the cluster), `--slots N` (`-pe smp N`; `--tmem` is then per core), `--gpu`,
`--gpu-type 'a40|l40s'`, `--h-rt` (jobs of at most 1:00:00 use the fast-return test queue), `--tmem`, `--pull a,b`,
`--dry-run`, and the payload as `-- command...`, `--cmd '...'`, `--script file.sh` or `--smoke`.

Rules that save a wasted job: sync before submitting (`hpc_sync.sh code runs`), since the job
runs the code on the cluster; a payload reads and writes `runs/<run>/` on the cluster, so list
what you need back in `--pull`; verify success by the artifacts, not by STATUS=0 alone.

## Automated runs + email on completion
```bash
python3 scripts/notify_email.py --env-file .env --test   # check the SMTP path (Gmail app password in SMTP_PASS)
bash scripts/watch_runs.sh                                # foreground loop; Ctrl-C to stop
```
Unattended: install `scripts/com.honglifu.hpcwatch.taxonomy.plist.example` as a user
LaunchAgent (`caffeinate -i`, no admin). Without `SMTP_*` in `.env` the watcher still pulls
logs and results and prints the outcome; it only skips the email.

## Troubleshooting
- `Eqw` in `qstat`: `qstat -j <id>`, fix the cause (usually a missing directory), `qmod -cj <id>`.
- Job gone from `qstat` with no `DONE` line: the watcher reports CRASHED after
  `WATCH_CRASH_GRACE` seconds. Check `jobs/logs/tax_<tag>.o<jobid>` on the cluster; a job killed
  at `h_rt` leaves no message.
- `rsync: connection unexpectedly closed`: the quota is full, or the master died.
- `ssh: keyword controlpath extra arguments`: a `ControlPath` with a space in it. These scripts
  keep the socket in `~/.ssh/sockets`, so this appears only if `HPC_CONTROL_DIR` was set to such a path.
