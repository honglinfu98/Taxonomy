# Task A–D experiment protocol (v2)

Baseline agreed 2026-12-28. Use this protocol for future experiments unless the user requests a change. Keep comparisons and exploratory variants in separate run directories. This protocol supersedes older v1 examples for new runs. It does not authorize paid calls, external transfers or cluster submissions.

## A. Establish types

Reuse `runs/v2/establishment/types.json`. Task A uses Fable 5.2 (`claude-fable-5-2`) with the extended corpus `sources/context/taxonomy_corpus.txt`. It discovers root types and records names, definitions, aliases, facet questions and citations. A type is a class; a facet is a question that distinguishes types. Do not prescribe the root count or estimate edge weights here. The current inventory has 1,394 types under 13 model-selected roots.

## B. Establish and weight is-a edges

Reuse `runs/v2/establishment/taxonomy_types.v4pro.json`. The graph for this baseline is a single-parent DAG. Task B uses the same corpus and Task A catalogue with `deepseek-v4-pro`. For each parent Y, score possible children X by next-token choice likelihood for “One kind of Y is X”. Normalize over siblings, average over five option orders and verify each parent's child weights sum to one within rounding tolerance. These weights are not item frequencies or Task C confidence scores.

The recorded run (`edges.v4pro.json`, field `run`) uses `choice`, five orders, 18 options per question, top 20 log probabilities, seed 0, 203 parents and 1,381 weighted edges. The display root `DLT taxonomy` and residual edges are not weighted types. Do not substitute the older 93-node graph. Do not regenerate A or B just to run C or D.

Snapshot SHA-256 values, in order: extended corpus, A inventory, B weighted graph. From the repository root, check with `shasum -a 256 sources/context/taxonomy_corpus.txt runs/v2/establishment/{types.json,taxonomy_types.v4pro.json}`.

```text
b39f6cdaf722323937aed9ca1bbdd7444562b38c71e0510ef73190c6823eb2af
3a2438f1b4296660d047da603336e28908772418732f80b8948faae879b8f72b
01d65512f13b507d430da01e52ecee1788b094927e2e40f6408f5bd93fe5700a
```

## C. Classify substantive subjects

- Use DLT-Corpus paper, patent and sampled tweet IDs. Preserve the seeded order (seed 7). No keyword screening. For additional batches exclude earlier IDs explicitly; historical offsets from keyword-filtered runs do not apply. For paired comparisons use identical IDs and record any overlap with earlier experiments.
- Default to `--text-mode full` for new discovery inputs. Read the complete available paper, patent including claims, or tweet. Verify full-text hashes and process all parts of oversized documents before combining choices. Do not silently fall back to excerpts. For `--text-mode excerpt` use the title plus up to 450 abstract words, falling back to the first 6,000 body characters capped at 450 words if the abstract has fewer than 40 words; tweets are capped at 450 words. Keep modes in distinct tags. For a controlled comparison hold prompts, batch composition and model settings fixed where possible; report differences.
- The working classifier is the official DeepSeek Flash API (`deepseek-flash`, V4.1-Flash-1214 in the baseline), temperature 0, thinking disabled. Record the served model/version when available. Use the DeepSeek pilot or Flash window runner, **not** the generic `task_c` command's Modelflare default. Keep the corpus, type catalogue and ordered item group stable before changing node questions. Measure cache hits; do not assume guaranteed reuse.
- At each parent assess all immediate children across relevant facets. Assign every supported type. Only choose `other__<parent>` when none applies; an existing child takes precedence over a conflicting stop. At the root reserve `none` for off-topic items. A missing answer is incomplete, not `other`. Preserve confidence, verbatim evidence, verification flags and decision paths. Attach IDs directly only to final leaves or `other`; count distinct items separately for branch totals.
- Use local off-peak execution unless otherwise requested. Check current rates, UTC window and budget before sending. The previous full-text pilot used five workers and groups of five; excerpt runs generally used groups of ten documents or 25 tweets. Record actual grouping, not just the journal's per-item batch field. No past spending cap carries forward.

## D. Discover candidate types (formerly D3.2)

Task D does not repeat Task C. Start with a complete full-text run. For each `other` leaf independently, retrieve the existing normalized 384-dimensional `all-MiniLM-L6-v2` vectors for its direct items. Join documents by ID and tweets by verified shard-local vector row. Do not recompute vectors or pool residuals across parents. Retain noise and undersized groups. Use cosine DBSCAN; record radius and minimum samples. The exploratory NFT/trading trial used ε = 0.25 and MinPts = 5, not a universal optimum.

For each candidate cluster, supply full texts and the local taxonomy branch (ancestor path, parent, facets, definitions, aliases and descendants). Large clusters can use evidence batches followed by synthesis. Check names and aliases against the entire inventory and review semantic overlap across branches. Require verifiable quotes from at least two distinct items. Separate new types or facets from existing types, mixed clusters, inadequate evidence and out-of-scope items. Proposals do not modify the baseline. A proposed edge or new type requires review before Task B integration and targeted Task C reassessment of the entire affected branch. Keep discovery items separate from independent evaluation items.

`python scripts/classify.py task_d --run TAG --items FULL_INDEX_DIR --eps 0.25 --min-samples 5 --out NEW_DIRECTORY` runs offline clustering. Specify `--parent` to restrict the branch. `--send` transmits cluster texts for discovery and requires authorization. Use a fresh output directory per variant. The original NFT/trading experiment used excerpt-derived groups and full-text discovery; label it exploratory. `utility_nft` remains provisional, not part of the baseline.

## Optional self-maintenance: D → B → C → D

When automated updating is requested, use `taxonomy/classification/maintenance_loop.py` via `task_d --auto-update`. Ordinary Task D stops after discovery. The full pipeline is `A → B → C → D → (B → C → D)*`; Task A is not regenerated inside the loop.

1. **D:** Discover candidates from the current complete full-text Flash run. Review proposed types and facets for novelty, parent fit and evidence. Empty approval stops the loop. Keep proposed roots and changes to existing parentage out of this automated path.
2. **B:** Add approved child types to a versioned copy, preserving explicit parentage. Recompute all weights for each affected sibling set using the baseline choice protocol. Abort on failed scoring, missing orders or invalid normalization.
3. **C:** Reassess all items reaching each changed parent, including those previously assigned to siblings. Replay unaffected decisions, rebuild direct memberships and verify completeness. Never promote a partial result.
4. **D:** Run discovery again on the updated residual populations with the same DBSCAN parameters. Always finish on D, even at the configured update limit. Stop if no candidate is approved, validation fails or the budget guard prevents another request.

Keep the original snapshot and each round separate. The review gate and cumulative budget apply across resumes. See `taxonomy/classification/README.md` for the command and approval format.

## Before reporting a run

1. Record source counts, selection history, source IDs, model, prompt and taxonomy versions, text mode, grouping, parameters, time window and budget. Use fresh tags unless intentionally resuming a compatible journal. Check `git status` for uncommitted changes affecting reproducibility.
2. Verify unique item counts, overlap policy, unanswered decisions, off-topic counts, evidence matches and agreement between direct DAG memberships and final labels. A successful process exit alone is insufficient. Distinguish unique items from label assignments.
3. Aggregate actual usage logs, including retries and resumes. Report cache hits, uncached input, output, elapsed time and estimated cost separately from confirmed billing. Treat missing usage as unknown. Never infer accuracy from coverage alone.
4. Preserve original outputs. The historical 15,000-item excerpt comparison combines `flash1500`, `flash3000_offset1500`, `flash500_papers_5000_patents_unfiltered` and `flash5000_tweets_unfiltered`. The first 4,500 papers were keyword-selected. The 300-item `flash_full_100_each` pilot and `utility_nft_excerpt_trial` reuse items; do not add them as new observations.
