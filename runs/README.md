# Runs

One folder per version of the research. Scripts read and write `runs/{run}/`, where `{run}`
is the environment variable `TAXONOMY_RUN` (default `v2`, set in `taxonomy/settings.py`).

| Run | State | Contents |
|---|---|---|
| `v1/` | frozen, git tag `v1` | Part 1 with the verbalised Haiku 5.5 Task B run of 2026-10-26 (93 term types, 279 edges); evolution v0 to v6 over six tagged iterations; retrieval index summary and benchmark; evaluation; RQ5 baselines, RQ6 ablations, RQ7. These files are byte-identical to `output/` at tag `v1`. |
| `v2/` | active | `establishment/` only so far: the v1 Task A catalogue (`term_types.*`, copied unchanged) and the Task B run of 2026-11-06 from DeepSeek token probabilities (174 edges), with the radial and comparison dashboards. `establishment/repeats/is_a.haiku.json` is the v1 `is_a.json`, kept as the comparison baseline. |

To work on the frozen results, prefix a command with `TAXONOMY_RUN=v1`. Scripts that write
will overwrite v1 files when run that way, so use it for reading (queries, dashboards, tables).

The Part 2 evolution of a new run seeds itself: the first call that needs a catalogue copies
`runs/{run}/establishment/term_types.json` and `taxonomy_dag.json` to `runs/{run}/evolution/v0/`.
