# Published runs

Every run folder has `meta.json` (model, seeds, businesses, setups), `runs.jsonl` (every
probe question and answer, with its grade, and what each setup learned), `summary.json` and
`report.md`. A report can be rebuilt from its runs with `python3 run.py --report <folder>`.

| Folder | Suite | Businesses | Seeds | Setups |
|---|---|---|---|---|
| `final-20261208` | v1 | the original four | 0–19 | the seven built-in setups |
| `v2-final-20261208` | v2 | the original four | 0–4 | the seven built-in setups |
| `heldout-20261208` | v2 | the four held-out businesses | 0–2 | the seven built-in setups |

Ithostat's runs are not published; see "Ithostat" in the main README.
