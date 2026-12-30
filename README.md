# Taxonomy

For new runs, follow the [current Task A–D experiment protocol](docs/EXPERIMENT_PROTOCOL.md). It identifies the v2 baseline and distinguishes it from the historical runs below.

Build a **dynamically self-maintaining DAG taxonomy** of cryptocurrency / DLT
concepts, used to **tag content** and to **retrieve it fast** by walking the graph
instead of searching flat text. Nodes are concepts (terms and the classification
dimensions that organise them), edges are "is a kind of" / "is classified by"
relations, and the graph is a DAG because a concept can sit under more than one
parent (a payment stablecoin is both an *asset referencing a fiat currency* and a
*regulated payment instrument*). Every node is grounded in cited source passages,
so the taxonomy can be audited and regenerated when the sources change.

## Overview

The main pipeline of the project and the paper is the figure
`paper/figs/taxonomy_pipeline.pdf`. It has three stages, read from left to right.
**Taxonomy generation** builds the DAG from a definitions-first corpus held in a cached
system instruction: Task A generates the types (the nodes) and Task B the is-a
relations (the edges). **Classification and update** tags content onto the DAG (Task C)
and lets the DAG maintain itself by discovering new nodes (Task D). **Information
retrieval** indexes the tagged items as bitsets on the DAG, precomputes the bitset of
every node over its descendants, and answers bit-operation and facet queries. The three
parts below are these stages.

| Part | Role | Status |
|---|---|---|
| **1. Taxonomy generation** (Tasks A, B) | Establish the graph from a grounded corpus of legal instruments and academic taxonomies. | **complete (2026-10-26)**: `taxonomy/establishment/`, `runs/{run}/establishment/` |
| **2. Classification and update** (Tasks C, D) | Tag content onto DAG nodes; maintain the DAG from node statistics (information gain, reach-a-leaf AUC, effective leaves / nodes) and discover new nodes from impurity. | **complete for the on-topic DLT-Corpus (2026-10-26)**: `taxonomy/classification/`; 6 iterations, 36,702 items, seed v0 -> v6 (93 -> 132 types, 317 -> 549 values), $19.3 |
| **3. Information retrieval** | Index the tagged content on the DAG and retrieve it by graph operations: reachability closure, weighted is-a paths, lowest common ancestors, information content, facet gain for the best next question. | **first version (2026-10-26)**: `taxonomy/retrieval/`, `runs/{run}/retrieval/`; 33,581 items indexed, queries in 2 to 11 us (3,400 to 10,000x faster than flat scans); NDCG@10 0.60 on judged queries vs 0.31 for BM25 |

The ontology is types connected by **is-a** only. Each edge carries P(X is-a Y) so
that Part 3 can maintain the graph by **information gain** (bits resolved per node and per
root-to-leaf descent), **AUC** of the reach-a-leaf curve (how quickly branches end) and
**how many leaves are needed** (effective leaves), all computed in `taxonomy/establishment/dag_metrics.py`.

A **type** is a classification dimension along which definitions
discriminate, e.g. *issuer type*, *reference asset*, *legal status*, *consensus
mechanism*. A **term** is a thing classified (e.g. *e-money token*). Task A yields
the dimensions; later tasks populate and link the terms under them. The code and the
result files call a type a *term type* (`term_types.json`, the `term_types` key); the two names
mean the same thing. The Task A and Task B prompts say *type* and define a taxonomy as an
ontology without non-taxonomic relations or axioms (since 2026-12-20). The prompts of run v1
(`taxonomy/establishment/prompts_v1.py`, used when `TAXONOMY_RUN=v1`) and the Task C and
discovery prompts still say *term type*.

## Repository Structure
- `taxonomy/`: the core package, one subpackage per stage: `corpus/` (PDF extraction and
  corpus builder), `establishment/` (Part 1: prompts, Task A/B runners, DAG metrics,
  dashboards), `classification/` (Part 2: sampler, Task C tagging, maintenance, evolution,
  `MAINTENANCE.md`), `retrieval/` (Part 3: DAG index, graph structures, query engine,
  benchmark), `evaluation/` (gold set, tagging F1 with baselines, retrieval P@k / NDCG@k),
  `baselines/` (RQ5 catalogues and RQ6 ablations), `rq7/` (CoinGecko descriptions and
  classifiers). `settings.py` holds every path and the active run; `llm_context.py` and
  `llm_deepseek.py` are the Claude and DeepSeek clients.
- `scripts/`: command-line entry points, one per stage (`build_corpus.py`, `establish.py`,
  `classify.py`, `retrieve.py`, `evaluate.py`, `baselines.py`, `rq7.py`). Each dispatches to
  the module of the same task, so `python scripts/classify.py tag` and
  `python -m taxonomy.classification.tag` are the same command. Also the **automated HPC
  runner + email watcher** (`hpc-common.sh`, `hpc_sync.sh`, `submit_run.sh`, `watch_runs.sh`,
  `notify_email.py`).
- `docs/`: `RUNBOOK.md` (code map, cluster access, run scripts, troubleshooting).
- `sources/`: the documents the corpus is built from: `legal/` (21 PDFs: EU, UK, US, FATF,
  Basel, FSB, IOSCO, UN, CoE) and `context/` (six papers and the two derived corpus
  files: `taxonomy_corpus.txt`, the extended corpus of 826K tokens, held under 850K, that every
  run after v1 reads, and `taxonomy_corpus_v1.txt`, the definitions-only
  corpus of about 234K tokens that run v1 used).
- `runs/`: results, one folder per version of the research (`v1/` frozen at git tag `v1`,
  `v2/` active); see "Versions and runs" and `runs/README.md`.
- `data/`: downloaded DLT-Corpus shards and drawn samples (gitignored, shared by all runs).
- `paper/`: LaTeX source of the WWW '27 paper (`main.tex`, `section/`, `figs/`, `tables/`),
  `scripts/` (table generators), `reports/` (standalone reports with committed PDFs) and
  `notes/`.
- `reference/`: reference PDFs with `candidates.bib` and a reading guide in its `README.md`.
- `WWW/`: exemplar papers from The Web Conference, indexed in its `README.md`.
- `.claude/skills/`: project skills for Claude Code (`human-prose-academic`).
- `notes.md`: working notes.

## Quick Start

### 1. Set up the environment

```bash
chmod +x setup_repo.sh
./setup_repo.sh
. venv/bin/activate
cp .env.example .env   # fill in ANTHROPIC_API_KEY and DEEPSEEK_API_KEY (and HPC_* / SMTP_* if used)
```

`setup_repo.sh` creates a local `venv/`, installs `requirements.txt`, and drops a
`.pth` file into the venv so `import taxonomy` works from anywhere once the venv
is active. There is no `pyproject.toml`; the package lives flat at the repo root.
`pdftotext` (poppler) must be on PATH to rebuild the corpus.

### 2. Build the corpus

```bash
python scripts/build_corpus.py          # rebuild both corpus files in sources/context/ from the PDFs
```

### 3. Establish the taxonomy (Part 1)

The LLM (Claude, default `claude-haiku-5-5`) is fed one fixed context, the
**taxonomy corpus** (`sources/context/taxonomy_corpus.txt`), built from 21 legal PDFs in
`sources/legal/` and three taxonomy papers in `sources/context/`. Run v1 used the definitional
sections only (`taxonomy_corpus_v1.txt`, ~234K tokens). Later runs read the extended corpus
(825,942 tokens on `claude-fable-5-2`, held under 850,000): the same sections
first in every document, followed by the recitals, scope, classification, authorisation and
conduct provisions of the crypto-asset instruments and the substantive chapters of the guidance
and reports, as listed under `EXTENDED` in `taxonomy/corpus/sources.py`, and then the other
three papers of `sources/context/` as documents 25-27 (`PAPERS_EXTENDED`). The corpus sits behind a
1-hour prompt-cache breakpoint, so each task is a cheap query on top of the same context.

| Task | Question to the LLM | Output |
|---|---|---|
| **A. Type generation** (done 2026-10-26) | Which *classification dimensions* (types) does the corpus use, explicitly or implicitly, to classify assets, technologies, actors, activities and obligations? Every dimension and value must cite `[doc index, section label]` with a verbatim quote. | `runs/{run}/term_types.json`: 93 types, 480 citations, 98% verified against the corpus (`runs/{run}/term_types.verification.json`) |
| **B. Is-a hierarchy** (done 2026-10-26) | For each type X, over the other types Y in its category: how probable is it that *X is-a Y* (Y is the more general dimension X specialises)? Answer is a probability distribution over candidate parents (renormalised to sum to 1 after removing the model's `none` entry), each entry with rationale and citations. Context = the same corpus plus the Task A catalogue. | `runs/{run}/taxonomy_dag.json` (the DAG: 93 nodes, all 279 acyclic weighted edges, no threshold, with metrics), `runs/{run}/is_a.md` (tree view), `runs/{run}/is_a.json` (all distributions), `runs/{run}/dag_metrics.json` (metrics when hiding edges below each weight), dashboard `runs/{run}/is_a_dashboard.html` |

```bash
python scripts/establish.py term_types     # Task A -> runs/{run}/establishment/term_types.json
python scripts/establish.py is_a           # Task B -> is_a.json, taxonomy_dag.json, dag_metrics.json
python scripts/establish.py dashboard      # DAG viewer -> runs/{run}/establishment/is_a_dashboard.html
```

`taxonomy/establishment/README.md` documents Part 1 in full (corpus construction,
prompts, runners, consolidation rules, metrics, results). The published DAG viewer is
https://claude.ai/artifact/4fCD72T7CAUmyLzjmcpFne.

### 4. Classify and maintain the DAG (Part 2)

The DAG is the label space. Content is tagged onto its nodes; node statistics drive the
three self-maintenance objectives (information gain, AUC of the reach-a-leaf curve,
effective leaves / nodes); entropy impurity at a node marks where new values or
types are discovered from the content. Retrieval over the DAG is Part 3. Content: the **DLT-Corpus** (scientific
literature and USPTO patents from `ExponentialScience/dlt-corpus` on Hugging Face), sampled
in proportion for cost. The pilot tags items with Haiku 5.5 and the catalogue of types
and values (with is-a parents) cached in the prompt; the tagged items will train an
in-house classifier to replace the LLM for bulk tagging.

```bash
python scripts/classify.py sample --iter K     # batch -> data/dlt_corpus/sample_iterKK.jsonl
python scripts/classify.py tag --iter K        # Task C tagging -> runs/{run}/evolution/iter_KK/
python scripts/classify.py maintain --iter K   # label space, objectives, discovery at impure nodes
python scripts/classify.py evolve --iter K     # consolidate accepted candidates -> next catalogue version + log
```

Mechanism: `taxonomy/classification/MAINTENANCE.md`. Pipeline, data and results:
`taxonomy/classification/README.md`. DAG evolution from the v0 seed: `runs/{run}/evolution/evolution.md`.

### 5. Retrieve over the DAG (Part 3)

Tagged items become bitset postings on the DAG nodes (direct, per value, and subtree
closure). Queries are boolean combinations of nodes, values, strength-restricted subtrees
and categories, evaluated with integer set algebra; results are ranked by tag confidence
weighted by the best is-a path strength (Task B weights), generalised by the lowest common
ancestor of the query nodes, expanded to similar nodes when few items match, and narrowed
by the facet with the highest expected information gain, which is the retrieval-time use
of the same objective that maintains the DAG in Part 2.

```bash
python scripts/retrieve.py index        # index.pkl from all tagged iterations
python scripts/retrieve.py query 'consensus_mechanism="proof of stake" AND privacy_enhancement'
python scripts/retrieve.py query --text "zero-knowledge proofs for private payments"
python scripts/retrieve.py benchmark    # runs/{run}/retrieval/benchmark.md
```

Details and results: `taxonomy/retrieval/README.md`.

### 6. Evaluate

Held-out gold set (300 items, two-pass strong-model annotation, adjudicated), tagging
Micro-F1 / Macro-F1 for the DAG-guided tagger against a zero-shot flat-label LLM and a
supervised TF-IDF + logistic regression baseline over three runs with sd, and retrieval
P@k / NDCG@k on judged queries with latency for the DAG index against flat tags and BM25.

```bash
python scripts/evaluate.py gold select && python scripts/evaluate.py gold annotate
python scripts/evaluate.py tagging --runs 3
python scripts/evaluate.py retrieval --runs 3
```

Protocol and results: `taxonomy/evaluation/README.md`, `runs/{run}/evaluation/`, `paper/tables/eval_*.tex`.

### 7. (Optional) Automated HPC runs with email on completion

Submit a stage to the UCL CS cluster and walk away; the watcher pulls the results back and
emails you when the run finishes:
```bash
bash scripts/hpc-common.sh open        # seed the SSH ControlMaster
bash scripts/hpc_sync.sh code runs data && bash scripts/hpc_sync.sh env   # code, inputs, venv on the cluster
bash scripts/submit_run.sh --tag tag_iter03 --slots 4 --tmem 2G --h-rt 2:00:00 \
     --pull runs/v2/evolution/iter_03 -- python scripts/classify.py tag --iter 3 --workers 32
bash scripts/watch_runs.sh
```
The stages that call an LLM API are bound by the API rate limit, so the cluster gives them
unattended and side-by-side runs; CPU slots (`--slots`) and GPUs (`--gpu`) speed up local
compute. See `docs/RUNBOOK.md` for the deploy steps, the API keys on the cluster and the
unattended (launchd) setup.

## Versions and runs

Every result lives under `runs/{run}/`, where `{run}` is the environment variable
`TAXONOMY_RUN` (default `v2`). All paths are defined once in `taxonomy/settings.py`.

| Run | State | Contents |
|---|---|---|
| `runs/v1/` | frozen, git tag `v1` | The first version: Part 1 with the verbalised Haiku 5.5 Task B run (93 types, 279 edges), evolution v0 to v6 over six tagged iterations, retrieval index and benchmark, evaluation, RQ5 to RQ7. |
| `runs/v2/` | active | So far Part 1 only: the v1 Task A catalogue (copied unchanged) and the Task B run from DeepSeek token probabilities (174 edges) with its dashboards. |

```bash
python scripts/establish.py is_a --dry-run                            # works on runs/v2/
TAXONOMY_RUN=v1 python scripts/retrieve.py query --node ledger_purpose   # reads the v1 results
```

The figures quoted in this README and in the package READMEs are v1 results unless a
passage says otherwise. Two locations are shared by all runs. `data/` holds the
downloaded DLT-Corpus shards and the drawn samples, so iteration k of a new run tags the
batch that iteration k of v1 tagged unless another sample file is passed with `--sample`;
the v1 index reads item texts from those sample files, so they must not be redrawn.
`paper/tables/` is overwritten by the evaluation scripts with the numbers of the active run.

## Results

Headline figures per part are in the Overview table; protocols and full tables are in the
package READMEs. The three further studies below use the Part 1 catalogue.

### RQ5: catalogue baselines (`taxonomy/baselines/`, Haiku 5.5)

Four alternative ways to build the catalogue from the same corpus, scored on citations verified,
LLM-judged agreement with ours, coverage of the 39 dimensions of the two taxonomy papers in the
corpus, structure after Task B, and type-level F1 when tagging the gold items (table:
`runs/{run}/baselines/rq5.md`, `paper/tables/rq5.tex`). Zero-shot without the corpus reaches 32
types and 0.30 judged agreement with ours; chunked RAG 81 types at 0.47; RAPTOR 65 at 0.43;
TnT-LLM 170 at 0.33 with no citations. Our run-to-run agreement is 0.60 by the judge. Downstream
type micro-F1: ours 0.34, RAG 0.24, zero-shot 0.20, RAPTOR 0.18, TnT-LLM 0.12 (biased toward ours:
the gold is in our label space). RQ5 cost $8.83.

### RQ6: Task A ablations (`taxonomy/baselines/ablate.py`, `rq6.py`)

One Task A run per ingredient removed or changed, scored like the RQ5 baselines (table:
`runs/{run}/ablations/rq6.md`, `paper/tables/rq6.tex`). No manifest: 62 types, 21% of citations
relabelled (1.5% with it). No citation requirement: 39 types, recall of the main run 0.36. No
definitions block: 111 types, precision 0.57. Effort low: 46 types. Model repeats: Haiku 76
(judged agreement 0.60), Sonnet medium 54 (0.52), Sonnet high 72 truncated (0.57). RQ6 cost $1.55.

### RQ7: Web-sourced token descriptions (`taxonomy/rq7/`)

378 CoinGecko token descriptions classified into the site's own 28 categories (independent gold).
As prompt context the catalogue does not raise an LLM classifier (micro-F1 0.570 vs 0.571
without it). The ontology tags alone, without the description, reach 0.535; as features for
logistic regression 432 tag indicators match 8,334 TF-IDF features on micro-F1 and beat them on
macro-F1 (0.40 vs 0.26); words + tags is best (0.51 / 0.42). Table `runs/{run}/rq7/rq7.md`,
`paper/tables/rq7.tex`, failure cases `runs/{run}/rq7/failure_cases.md`. RQ7 cost $1.73.
