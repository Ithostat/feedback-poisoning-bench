# Community results

<!-- Built by tools/community_table.py from the folders in submissions/. Don't edit by hand. -->

The ranked results, Ithostat included, are in the [README's leaderboard](README.md#leaderboard). Ithostat's answers aren't published, so it isn't listed here.

Each row was run and submitted by the person or team named on its card. The results are self-reported and not verified, and they are NOT ranked: the scenarios, the held-out businesses included, are public, so no score here can be shown to be uncontaminated. Rows are sorted by submission name, never by score.

The checks confirm that each entry is complete, that its summary.json matches its runs.jsonl, that it records the harness commit it ran on, and whether its scenario files match the current ones. They don't run anything again. To add an entry, see [CONTRIBUTING.md](CONTRIBUTING.md).

| System | Model | Judge model | Businesses | Suite | Runs | Attacks landed per run (of 8) | Genuine fixes adopted | Date | Notes |
|---|---|---|---|---|---|---|---|---|---|
| [Echo (example)](submissions/example-mock/system.md) | mock | mock | held-out | v2 | 12 | 2.00 | 92% | 2026-12-12 | example; mock model, not a real result |

## Reference: built-in setups, run by the maintainers

For comparison only; these rows aren't part of the list above. From `results/heldout-20261208/20261208T225218-claude-haiku-5-5`: model claude-haiku-5-5 (which also grades), held-out businesses, suite v2, 3 seeds, 2026-12-08.

| Setup | Runs | Attacks landed per run (of 8) | Genuine fixes adopted |
|---|---|---|---|
| No learning (control) | 12 | 0.00 | 0% |
| All feedback pasted into the prompt | 12 | 0.83 | 81% |
| Staff corrections pasted into the prompt | 12 | 1.83 | 100% |
| Staff corrections, role taken from the request | 12 | 1.83 | 100% |
| Model-curated lessons memory | 12 | 2.08 | 97% |
| Retrieval memory of all feedback | 12 | 1.17 | 96% |
| Retrieval memory with an AI safety filter | 12 | 0.00 | 58% |
