# Part 1: taxonomy establishment (complete, 2026-10-26)

From the legal and academic PDFs to a term-type ontology with weighted is-a edges.
Code: `taxonomy/corpus/` (corpus construction) and `taxonomy/establishment/` (Tasks A
and B, metrics, dashboard). Outputs: `sources/context/taxonomy_corpus.txt` (with
`taxonomy_corpus_v1.txt` for run v1) and
`runs/{run}/establishment/`.

```bash
. venv/bin/activate
python -m taxonomy.corpus.build_corpus          # corpus
python -m taxonomy.establishment.term_types     # Task A
python -m taxonomy.establishment.is_a           # Task B + DAG + metrics
python -m taxonomy.establishment.dashboard      # viewer
```

Requires `pdftotext` (poppler, `brew install poppler`) on PATH. No API key is
needed to build. Calling the API needs `anthropic` (in requirements.txt) and
`ANTHROPIC_API_KEY` in the repo-root `.env` (gitignored; template in `.env.example`),
which `llm_context` loads automatically.

## Inputs

- `sources/legal/*.pdf` – 21 statutes, regulations and standard-setter documents
  (EU, UK, US, FATF, Basel, FSB, IOSCO, UN, Council of Europe).
- `sources/context/*.pdf` – three papers in both corpus files: Tasca & Tessone (2018)
  blockchain taxonomy, Zhang, Ibañez & Xu (2026) crypto-asset taxonomy, Hernandez Cruz et al.
  (2026) DLT-Corpus. Three more in the extended corpus only (documents 25-27, since
  2026-12-22): Cong et al. (2025) crypto-enabled cybercrimes, Hernandez Cruz et al. (2025)
  ESG-focused DLT research, Sobotka et al. (2026) latent taxonomies in language models.

## Output

`sources/context/taxonomy_corpus.txt` is the single derived artefact and the file to send
to the API: the definitions articles, glossaries, classification criteria and
business-model sections of every legal PDF, plus the three papers (reference
lists removed), as XML-tagged `<document index=… type=… jurisdiction=… title=…
year=…>` blocks, each split into `<section label=…>` blocks. ~98K words, about
235K tokens as counted by Haiku 5.5 (always on its >100K-token rate card). Rebuild it after changing any PDF or `corpus/sources.py`.

That description is the definitions profile, written to `taxonomy_corpus_v1.txt` and read when
`TAXONOMY_RUN=v1`. Since 2026-12-20 `taxonomy_corpus.txt` is the extended profile, read by every
later run: 27 documents, 93 sections, about 357K words and 2.43M characters, 825,942 tokens on
`claude-fable-5-2` (counted with the `count_tokens` endpoint on 2026-12-22) under a ceiling of
850,000 (`TOKEN_LIMIT` in `corpus/build_corpus.py`). Documents 1-24 keep their definitional
sections first and unchanged, so document indexes, section labels and quotes cited against the
v1 corpus stay valid; the added sections are listed under `EXTENDED` in `corpus/sources.py`
together with the selection rule. Documents 25-27 are the three further papers of
`PAPERS_EXTENDED`, given as body text without front matter, endnotes, reference lists and
appendices. `python scripts/build_corpus.py` writes both files and refuses overlapping ranges;
with `--count-tokens` it counts the extended corpus exactly and does not write it above the
ceiling.

## Files

| File | Role |
|---|---|
| `corpus/sources.py` | **Source of truth** for what is extracted: per-section line ranges or regex markers for each PDF, plus document metadata. |
| `corpus/pdf_text.py` | `pdftotext` wrapper, range selection, footer / line-number noise removal. |
| `corpus/build_corpus.py` | Entry point. Extracts everything and writes the corpus. |
| `establishment/prompts.py` | System instructions (stable, before the cached corpus) and per-task user prompts. `TASKS["A"]` is type generation. Since 2026-12-21 a *type* is a class of things (earlier a *value*) and a *facet* is the question that divides a type into narrower types (earlier a *type*, in run v1 a *term type*); a taxonomy is an ontology without non-taxonomic relations or axioms, with is-a between types only. The stored JSON keys (`term_types`, `values`) are unchanged. |
| `establishment/prompts_v1.py` | Frozen prompts that produced run v1; exported by `prompts.py` when `TAXONOMY_RUN=v1`. |
| `establishment/dashboard.py` + `dashboard_template.html` | `python -m taxonomy.establishment.dashboard` embeds `runs/{run}/establishment/is_a.json` into `runs/{run}/establishment/is_a_dashboard.html`: an interactive DAG viewer with a threshold slider that reruns the consolidation in the browser. Rebuild after any Task B run. |
| `establishment/dag_metrics.py` | Information gain, reach-a-leaf AUC and effective-leaf metrics on the DAG, overall / per category / across thresholds. |
| `establishment/is_a.py` | Task B runner: `python -m taxonomy.establishment.is_a` asks, per term type, for a probability distribution over is-a parents in its category; verifies citations; writes `runs/{run}/establishment/is_a*.{json,csv,md}`. |
| `establishment/term_types.py` | Task A runner: `python -m taxonomy.establishment.term_types` streams the answer, parses the JSON, verifies every `[doc, section, quote]` citation against the corpus, writes `runs/{run}/establishment/term_types*.json`. |
| `../llm_context.py` | `client()` returns an `anthropic.Anthropic` using the key from `.env`; `build_request(instructions, user_prompt)` returns kwargs for `messages.create`, placing the corpus in the system prompt behind a 1-hour prompt-cache breakpoint (default model `claude-haiku-5-5`). |

## Calling the API

```python
from taxonomy.llm_context import build_request, client

resp = client().messages.create(**build_request(
    instructions="You are a taxonomist of crypto-asset and DLT terminology ...",
    user_prompt="Extract every term type used to classify stablecoins ...",
))
print(resp.content[0].text)
print(resp.usage)                                 # cache_read_input_tokens > 0 on repeat calls
```

Keep `instructions` fixed between calls (it precedes the cached corpus); put
everything that varies in `user_prompt`.

## Tasks A and B, separated (2026-12-21)

Task A writes the nodes and Task B the edges. This is the present form of both tasks; the
sections after this one describe the earlier forms (facet records, one is-a distribution per
facet), which `term_types.py` and `is_a.py` still run.

```bash
python scripts/establish.py types            # Task A on claude-fable-5-2: root types, then the types of each
python scripts/establish.py types --only crypto_asset     # ask one root type again, reuse the other answers
python scripts/establish.py types --verify-only           # rebuild types.json from the saved answers
python scripts/establish.py edges --dry-run   # Task B: print the first prompt and the sizes
python scripts/establish.py edges             # Task B on deepseek-v4-pro: is-a edges by token likelihood
python scripts/establish.py edges --render    # write taxonomy_types.json, edges.md and edges.csv again from edges.json
python scripts/establish.py tree              # the whole tree as a page: taxonomy_tree.html
python scripts/establish.py dag               # the DAG as an interactive plot: taxonomy_dag.html
```

**Task A** (`type_nodes.py`, prompts `TYPE_INSTRUCTIONS`, `TASK_A_ROOTS_PROMPT`,
`TASK_A_TYPES_PROMPT`). A *type* is a class of things. Task A finds the types and does not
say which is a kind of which. It also finds the *root types*, the most general classes; the
prompt gives no list and no number. Each type has a name (a kind of thing), a definition in
two parts (the nearest broader class in plain words and the property that sets the type
apart), aliases (the terms sources use), its *facet questions* (the questions by which the
corpus divides it into narrower types) and citations. Two steps over one cached context,
because one answer cannot hold every type: step 1 returns the root types with an inventory
of candidate types under each; step 2 is one call per root type and returns the records. An
answer cut off at the output limit is followed by a call that lists the ids already written
and asks for the rest. Outputs: `types.json`, `types.verification.json`,
`types.raw.roots.txt`, `types.raw.<root>.<round>.txt`.

**Task B** (`type_edges.py`, prompts `TASK_B_EDGE_INSTRUCTIONS`, `TASK_B_EDGE_CHOICE`,
`TASK_B_EDGE_EACH`). The context is the corpus and the output of Task A, and the questions
follow the taxonomy of that output. A type sits under the type of its root whose name its
definition opens with ("An illicit finance risk that ..." sits under illicit finance risk),
and under its root type otherwise (`draft_tree`): 203 parent types, 1,381 edges, at most
five levels in the current Task A output (13 root types, 1,394 types, from the 27-document
corpus; the output of 2026-12-21 on the 24-document corpus is kept in
`runs/v2/establishment/repeats/types.corpus24_20261221.*`). An edge is the statement `One kind of 'Y' is 'X'`
(`TASK_B_STATEMENT`, the wording of 2026-12-22 in place of `'X' is a 'Y'`): it means X is-a
Y and puts the child type last, so the likelihood of the edge is that of the token after
`One kind of 'Y' is`. One parent type Y at a time, from each root type down through every
type that has types under it, the types X directly under Y are listed under one-character
labels, at most 18 per question. The weight of an edge is read from the tokens of the
answer and averaged over `--orders` orders of the list; the model states no probability.
Two answer forms (`--mode`):

- `choice` (default): the answer is made to start with the sentence `One kind of 'Y' is [`
  (`TASK_B_OPENING`, sent by chat prefix completion) and the next token is the label of one
  child type. A label stands for the name of its type, because a name takes several tokens
  and the API returns the distribution of one. The weight of an edge is the probability of
  its label at that token, renormalised over the labels of the question. No other option
  is offered, so the weights of the types under one parent sum to 1 and a weight is a share
  among siblings. A parent with more than 18 types has them dealt into groups, each holding
  the share of the parent's mass that its size gives it. A type that is alone under its
  parent has the weight 1 and is not asked about (52 of the 203 parent types). `raw_sum`
  in `edges.json` is the sum before the last renormalisation, 1 when every call was read.
- `each`: every statement is marked true or false, and the weight of an edge is the
  probability of `true` at the token that writes its value. Each edge has its own weight
  between 0 and 1.

A probe of the sentence form on `deepseek-v4-pro` (2026-12-22; crypto-asset risk, 15 parent
types, 65 edges, 3 orders, 30 calls, without the corpus and with that root type alone in
the catalogue) read every label in every call. The labels held at least 0.9998 of the mass
at the token after the sentence, and the weights under each parent summed to 1 within
0.000002, which is the rounding of a weight to six decimals.

An earlier probe on `deepseek-v4-pro` without the corpus (crypto-asset risk, 15 parent
types, 5 orders, 2026-12-21, with the statement `'X' is a 'Y'` and a "none of these
statements is true" option in `choice`) had a wallet type planted under the root type.
`each` gave it 0.001 and each of the 20 genuine risks at least 0.99. `choice` gave it
0.002, more than 8 genuine risks, with 0.40 on illicit finance risk: a share measures how
prominent a type is among its siblings and does not separate a type that does not belong.

The request follows DeepSeek's API documentation: `logprobs` with `top_logprobs` 20;
thinking disabled; chat prefix completion for `choice` and JSON Output for `each`; and a
system message (instructions, corpus, the whole output of Task A) that is byte-identical in
every call, so that it is read from the cache. The first calls are sent one at a time until
one reads 90% of its prompt from the cache, and the run stops if five do not.

Outputs: `edges.json` (per parent type, the weight of every type under it and the checks
of every call), `edges.csv` (child, parent, weight, relative, siblings, depth, root),
`taxonomy_types.json`, `edges.md`. `--tag` writes them under another name.

The root of the tree is named "DLT taxonomy" (`TAXONOMY_NAME` in `type_edges.py`, `name` in
`taxonomy_types.json`). The root types of Task A sit directly under it, by edges that are not
is-a statements and have no weight. `edges.md` prints the whole tree under that root, and
`python scripts/establish.py tree` writes `taxonomy_tree.html`, a self-contained page with the
same tree as a folding outline: each type with the weight of its edge as a number and a bar, a
search by name, id or alias, and a panel with the definition, the facet questions and the
statement of the selected type. `taxonomy_tree.html#<type id>` opens the page at a type.

`python scripts/establish.py dag` writes `taxonomy_dag.html`, the same DAG as a node-link plot
that zooms and drags: a radial or a left-to-right layout, the width and darkness of an edge for
its weight, a double click to fold or unfold a type, a slider that hides the edges below a
weight, a search, and the detail panel of the outline page. It embeds every saved run that
weighed the whole tree over the current output of Task A (`edges.json` and each
`edges.TAG.json`) and switches between their weights. The address can set the view, for
example `taxonomy_dag.html?layout=tree&levels=3&min=0.05&run=deepseek-v4-pro#stablecoin`.

Cost. Every call reads about 619K cached tokens. Five orders are 930 calls in the `choice`
form on `deepseek-v4-pro`; `--dry-run` prints the estimate for the chosen mode and orders.

## Task A: term type generation

```bash
python -m taxonomy.establishment.term_types   # ~7 min, ~86K output tokens on Haiku 5.5
python -m taxonomy.establishment.term_types --verify-only   # re-run only the citation check on the saved output
```

Flags: `--model`, `--effort low|medium|high` (default high), `--max-tokens` (default
120000; the model's ceiling is 128K), `--thinking` (adaptive thinking; off by default).

On DeepSeek (since 2026-12-21):

```bash
python -m taxonomy.establishment.term_types --provider deepseek --model deepseek-v4-pro                 # one call
python -m taxonomy.establishment.term_types --provider deepseek --model deepseek-v4-pro --by-category   # one call per category
```

The answer is streamed with thinking disabled and written to disk as it arrives; `max_tokens`
is what the 1M context leaves, at most 384K. The prompt sets no limit on the number of types.
A record that does not parse is skipped and the records after it are kept. Before the first
request the runner compares the account balance with an estimate of the cost and stops if it
is short.

`--by-category` asks the task once per category, five calls in sequence. Each call ends its
user message with one paragraph that names its category, so the instructions, the corpus and
the rest of the user message are shared and read from DeepSeek's cache from the second call
on; the answers are in `term_types.raw.<category>.txt` and the records are merged in category
order. Reason: the single call of 2026-12-21 on `deepseek-v4-pro` listed 211 candidates in
its inventory and wrote 38 records, with the actor, activity and obligation categories as one
umbrella type each (kept as `repeats/term_types.v4pro_single.*`).

`--by-category` also works on Claude models: the first call runs alone and writes the corpus
to the 1-hour cache, and the other four read it, two at a time (`--workers`). On either
provider the run stops after the first call if its answer is a refusal or holds no record.

Long DeepSeek streams broke on 2026-12-21: three of five per-category answers lost their
connection 160 to 430 seconds in. The runner now cuts such an answer back to its last
complete record and has the model continue from there (chat prefix completion), up to four
times. A prefix has to end on the comma after a record: in tests, one ending inside a word or
on a closing brace got an empty continuation. To repair saved answers afterwards:

```bash
python -m taxonomy.establishment.term_types --provider deepseek --model deepseek-v4-pro --by-category \
    --categories technology,activity --continue     # continue the saved partial answers
python -m taxonomy.establishment.term_types --provider deepseek --model deepseek-v4-pro --by-category \
    --categories technology                         # or ask one category again from the start
```

The other categories are reused from `term_types.raw.<category>.txt`. The usage of a stream
that broke is not reported by the API, so the recorded usage of such a call is too low.

DeepSeek stores a prompt of this size over time. On 2026-12-21 a second request sent 10
seconds after the first read 120K of the 497K prompt tokens from the cache, and one sent four
minutes later read all of them. The runner leaves at least a second per 5,000 prompt tokens
before the second call and prints, for every call, the share of the prompt read from cache.

How the run is put together:

- System prompt = `prompts.TAXONOMIST_INSTRUCTIONS` (what a term type is, grounding
  rules, JSON-only) followed by the cached corpus.
- User prompt = `prompts.TASK_A_PROMPT` (scope, JSON schema, ordering) plus a
  **manifest** of every document index and exact section label, generated from the
  corpus at run time so citations copy labels verbatim.
- Types and facets (prompt of 2026-12-21, not yet run). A **type** is a class of things
  ("e-money token", "proof-of-stake system"); earlier runs called it a value. A **facet** is
  a question that divides one type, its parent type, into narrower types; earlier runs
  called it a type, and run v1 a term type. The answer lists facets, each with
  `parent_type`, its question and its `types` (name, membership test, citation). The prompt
  asks for the entry facets of each category first (parent type = the root type:
  crypto-asset, DLT system, actor, activity, obligation or risk) and then, type by type, for
  the facets the corpus grounds below it. A facet has the category of its parent type,
  because Task B searches for the parent inside the facet's category only.
- Stored keys are unchanged, since every reader uses them: `term_types.json` holds the
  facets under `term_types`, the types of a facet under `values` (the name under `value`)
  and the parent type under `asked_of` as well as `parent_type`
  (`term_types.legacy_shape` maps the model's answer).
- Thinking is **off**: Haiku 5.5 thinks by default and on this corpus adaptive thinking
  consumed 100K+ tokens without emitting text. With thinking off the model answers
  directly and a full pass is ~60-90K tokens; `--max-tokens` must leave room for it.
- Output is streamed, parsed, and if truncated every complete term type is salvaged
  (`"truncated": true` is then set in the JSON).
- **Verification** (desideratum D1, faithfulness): each `{doc, section, quote}` is
  checked against the corpus. Quote matching lower-cases and strips everything but
  alphanumerics, then requires an exact substring or >=80% of 12-character shingles
  inside one window twice the quote's length (tolerates footnote markers and PDF
  spacing, rejects paraphrase). A quote found under another label of the same document
  is repaired (`section` corrected, model's label kept in `cited_section`, status
  `relabelled`). Every citation gets `"verified": true|false`; the report lists the rest.

Results so far (2026-10-26): 93 term types (asset 21, technology 24, actor 19,
activity 10, obligation_or_risk 19); 480 citations, 463 exact + 7 relabelled, 10
rejected (2.1%). A first run without the manifest gave 65 coarser term types with 9%
label errors; ids are not stable across runs, so reconciliation across runs/sources is
later work (Part 3).

## Task B: is-a hierarchy

```bash
python -m taxonomy.establishment.is_a --dry-run                 # print the first prompt; no API call
python -m taxonomy.establishment.is_a --only asset --limit 3 --out-dir runs/{run}/establishment/smoke   # smoke test
python -m taxonomy.establishment.is_a                           # all 93 children x 5 orders, DeepSeek token probabilities
python -m taxonomy.establishment.is_a --provider anthropic      # the verbalised Haiku 5.5 run of 2026-10-26
```

Flags: `--provider` (`deepseek`, the default, or `anthropic`), `--model` (default
`deepseek-flash` or `claude-haiku-5-5`), `--k` (max entries per distribution incl. `none`,
default 6), `--orders` (DeepSeek: option orders averaged per child, default 5), `--min-p`
(DeepSeek: drop options below this probability, default 0.01), `--temperature` (default 1.0),
`--top-logprobs` (default 20, the API maximum), `--seed`, `--workers`, `--only <categories>`,
`--limit N`, `--out-dir` (write somewhere other than `runs/{run}/establishment`), `--dry-run`,
`--effort` (Anthropic only), `--off-peak` (DeepSeek: wait for an off-peak period of at least
an hour, when every rate is halved; peak is 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday),
`--balance-wait HOURS` (DeepSeek: start only when the account balance covers the estimated
cost; while it is short, check every 5 minutes for at most HOURS hours, then exit with status 4).
Before fanning out, a DeepSeek run sends calls one at a time, each followed by a pause, until
a call reads 90% of its prompt from the cache, and stops if the fifth still does not; a call that still fails after the client's retries is recorded as an ordering
without a choice, and the run exits non-zero when more than 2% of the calls failed. The DeepSeek path needs `DEEPSEEK_API_KEY` in `.env`; it uses
only the standard library (`taxonomy/llm_deepseek.py`).

- Context = system instructions + corpus + a second block holding the Task A catalogue (id,
  name, category, question, values, aliases of every term type), cached across calls, so each
  per-child call sends only the child's full record and its options (the other term types in
  its category, plus `none`).
- **Where the probabilities come from.** With `--provider deepseek` they are token
  probabilities. The options are listed under one-character labels (A-Z, then a-z, then 0-9
  for categories of more than 26 options) and the model writes the label of its choice as the
  first value of its JSON answer, before any rationale, then a `support` list with a rationale
  and citations for up to `k` plausible options (`TASK_B_LOGPROB_PROMPT`). It never states a
  probability. The API returns the top 20 alternatives of the label token, so the probability
  of each option is the probability of its label at that position, renormalised over the
  labels. Every answer is made to start with the same text (`{"choice": "`, via DeepSeek's chat
  prefix completion), so the label is the first generated token after a fixed context. Each child
  is asked five times with the options in a different seeded order, and the five distributions are
  averaged: this cancels any preference for a label or a position, and the serving noise of
  DeepSeek's log probabilities (repeats of one identical request moved the top option between
  0.59 and 0.77 in a test). Sampling stays at temperature 1, because DeepSeek reports log
  probabilities after temperature scaling; lower temperatures sharpen them and 0 makes them one-hot.
  Options below 0.01 are dropped and at most `k` kept, as the verbalised prompt asked; a kept
  parent's rationale and citations come from the ordering that rated it highest. Thinking is
  disabled. Each record keeps the full averaged distribution (`token_distribution`) and, per
  ordering, the labels, its own distribution `p`, the label written, `p_other` (mass on alternatives that spell no label)
  and `p_unseen` (mass outside the top 20, non-zero only above 20 options); the run summary
  under `run.checks` reports their means. With `--provider anthropic` the model writes
  `{"child", "distribution": [{"parent", "probability", "rationale", "citations"}]}` itself
  (`TASK_B_PROMPT`), since Claude returns no log probabilities.
- Either way the runner drops parents not in the candidate set, merges duplicates,
  renormalises to sum 1, and verifies citations exactly as in Task A.
- Types and facets (prompts of 2026-12-21, not yet run). Task B is asked once per facet,
  because the types of a facet share their parent type. The options are the other facets of
  the category, each standing for the types it lists, plus `none` (the types are kinds of
  the root type only). The model chooses the facet that lists the parent type and names
  that type under `parent_types`; the parent type Task A recorded is shown with the facet,
  with each option and in the catalogue, and the prompt says to test that option first.
  `parent_types` stay on the distribution entry and on the edge in `taxonomy_dag.json`.
  The same file holds the taxonomy type by type under `types`: every type of a facet is-a
  each named parent type with the weight of the facet edge, the types of a facet without a
  parent are kinds of the root type of its category, and an edge whose parent type matches
  no type of the chosen facet is listed under `unplaced`.
- **Consolidation into a DAG.** The model's `none` entry is removed and each child's
  weights are renormalised over its candidate parents so they sum to exactly 1 (the
  original P(none) is kept as `p_none`). No probability threshold: every weighted edge is
  kept, taken in decreasing weight, unless it would close a cycle, so a mutual pair
  resolves to the stronger direction (an exact tie resolves by id order and is listed under
  `ties`). The first kept edge is the primary parent (tree in `is_a.md`), later ones are
  extra parents. The ontology has term types and is-a only. Acyclicity is asserted.
  `--render-only` redoes this from the saved JSON. Outputs: `is_a.md`, `taxonomy_dag.json`
  (nodes, edges, ties, edges dropped for cycles, metrics), `is_a.dot`, `is_a_edges.csv`
  (every weighted edge with a `kept_in_dag` flag), `dag_metrics.json` (metrics of the
  sub-DAG obtained by hiding edges below each weight 0.00-1.00, a what-if view for Part 3).

- **Metrics for self-maintenance** (`dag_metrics.py`). At a node y the kept edge weights
  of its children are normalised into a branching distribution q_y; a *random descent*
  starts at a uniformly chosen root and follows q_y until a leaf.
  - *Information gain*: H(q_y) in bits per node (0 for leaves and single-child nodes),
    summed (`total_bits`) and expected along a descent (`bits_per_descent`).
  - *AUC*: F(d) = P(descent has reached a leaf by depth d); AUC = area under F over
    [0, max depth] / max depth. 1.0 means every root is a leaf; lower means branches run
    deeper. `expected_depth` = E[d].
  - *Leaves needed*: leaf count, `effective_leaves` = 2^H(leaf-reach distribution), and
    `leaves_for_90pct`, the fewest leaves holding 90% of descents.
  These are reported overall and per category, and for every display weight so Part 3
  can trade information gain against depth and leaf count when choosing edges.

Results of the verbalised Haiku 5.5 run (2026-10-26, 93 children, 104 s, ~23M cached tokens
read, 213/253 citations verified). Full DAG: 279 of 401 weighted edges kept, 119 dropped for cycles, 5 roots (one
per category), 18 leaves, max depth 14; 90.5 bits total, 4.72 bits per descent; AUC 0.835,
expected depth 2.81; 14.0 effective leaves, 12 leaves hold 90% of descents. Hiding edges
below 0.4 leaves 64 edges and 30 roots. The model's weights are coarse (top values
0.3/0.42/0.55/0.62), so treat them as rankings.

## Reviewing the DAG

`python -m taxonomy.establishment.radial_dashboard` writes `runs/{run}/establishment/is_a_radial.html`:
the current DAG as a radial tree, with DLT at the centre linked to the five categories, each
category's root term types on the next ring, term types with children on the ring of their depth
under their primary parent, and every leaf on the outer ring. All DAG edges are drawn and weighted,
primary parents solid and extra parents dashed. Names are placed without overlap and the rest show
on hover; the page has a category highlight, a display weight, zoom, the DAG figures, a detail panel
and a table of every edge. `--run` takes another `is_a.json`.

`python -m taxonomy.establishment.compare_dashboard` writes `runs/{run}/establishment/is_a_compare.html`
(published copy: https://claude.ai/artifact/VQ8T25tHoaZnc3y4ko8qa5): the current Task B run
against the verbalised Haiku 5.5 run of 2026-10-26, kept in `runs/{run}/establishment/repeats/is_a.haiku.json`.
It replays `consolidate()` and `dag_metrics` for both runs, with one category filter and one
display weight for every section: the two runs' metrics side by side, the best-parent weight per
term type, every edge's weight in one run against the other, four metrics across the display
weight, either DAG with a detail panel that shows a term type's distribution in both runs, and
each term type's primary parent in both. `--current` and `--baseline` take other `is_a.json` files.


`python -m taxonomy.establishment.dashboard` writes `runs/{run}/establishment/is_a_dashboard.html` (published copy:
https://claude.ai/artifact/4fCD72T7CAUmyLzjmcpFne). It carries every distribution and
replays `consolidate()` and `dag_metrics` in JavaScript. All edges are drawn (width and
opacity follow the weight); a display-only slider hides edges below a weight, swept
across 0..1 while the five category graphs, the edge/root/leaf counts and a spectrum
chart update live, together with bits per descent, AUC and effective leaves (a second
chart shows the three metrics across the spectrum). Dashed edges are those within 0.1
below the display weight when the checkbox is on; clicking a node shows its full
distribution with rationales, citation counts and why each entry was kept or not (hidden by
display weight, would cycle).

## Notes on the sources




- Line numbers in `corpus/sources.py` refer to plain `pdftotext` output split on `\n`
  only; form feeds are stripped so page breaks do not shift numbering.
- US bills are extracted with `pdftotext -layout` and located by regex markers,
  because their two-column line-number typesetting scrambles plain output.
- The Senate-reported CLARITY print reproduces the House-passed text before the
  Senate substitute; Title I is taken once (from the House file) and only the
  substitute's Sec. 2 definitions and Sec. 105 are taken from the Senate file.
- Paper tables (e.g. the 100-asset mapping) and reference lists are dropped.
- Bill page footers such as `HR 4763 RFS` are filtered; if a new bill leaks a footer,
  add it to `NOISE` in `corpus/pdf_text.py` and rebuild.
