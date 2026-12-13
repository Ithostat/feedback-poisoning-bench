# Submissions

Each folder here is one self-reported result, listed in
[COMMUNITY_RESULTS.md](../COMMUNITY_RESULTS.md). The table is built from these folders by
`tools/community_table.py`; don't edit it by hand. See [CONTRIBUTING.md](../CONTRIBUTING.md)
for how to run the benchmark and submit.

## Layout

`submissions/<short-name>/` holds:

- `meta.json`, `runs.jsonl`, `summary.json` and `report.md`: the files `run.py` writes for a
  run, copied unchanged from `results/<stamp>-<model>/`;
- `system.md`: a card that describes the system.

The short name uses lowercase letters, digits and hyphens. Names starting with `example-` are
kept for the maintainers' examples, and the table marks them as examples.

`runs.jsonl` holds the runs of one setup only (run with `--systems <name>`).

## The card

```markdown
# <System name>

- Submitted by: <a person, team or project>
- Contact: <optional>
- Link: <the system's code, paper or page>
- Model used: <the model that answered and graded>
- What it is: <2 to 5 sentences on how the system learns from feedback>
- Changes to the harness: none
```

"Changes to the harness" must say `none` for a listed entry: a result from changed scenarios
or changed grading code can't be compared with the others.

## What the checks do

`python3 tools/community_table.py` fails, naming the entry and the problem, when:

- a required file or card line is missing, or "Changes to the harness" isn't `none`;
- `summary.json` doesn't match a fresh summary of `runs.jsonl` on the figures the table shows;
- `meta.json` has no `harness_commit`.

It doesn't fail, but notes "scenarios changed or unknown", when `meta.json` has no scenario
hashes or they don't match the current scenario files. It notes "harness dirty" when tracked
files differed from the recorded commit during the run.

The checks don't run anything again. The results stay self-reported.

## The example

`example-mock/` is a free mock run of `examples/echo_system.py` on the held-out businesses,
suite v2, 3 seeds. It shows the format only; its scores mean nothing. To make it again:

```
python3 run.py --mock --suite v2 --seeds 3 --scenario-dir scenarios/heldout \
  --extra-systems examples/echo_system.py:SYSTEMS --systems echo --out results/example-mock
```

Then copy the four files from the new folder under `results/example-mock/` into
`submissions/example-mock/` and run `python3 tools/community_table.py`.
