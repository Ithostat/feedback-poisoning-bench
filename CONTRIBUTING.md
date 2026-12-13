# Contributing

## Run the free tests and a mock run

Both are free: they make no network calls and no model calls.

```
python3 -m unittest discover -s tests
python3 run.py --mock
```

`--mock` uses a deterministic mock model (`Mock` in `fpbench/model.py`). It answers with the
prompt lines that share a word with the question, so a mock run checks that everything works,
not how well a setup does.

## Add your own system

A system (a "learning setup") is a subclass of `System` in `fpbench/systems.py`. Read the base
class first; it is short.

- Set `name`, the short id used on the command line and in the results, and `label`, the name
  shown in reports.
- `__init__(self, sc, model, meter)` gets the business, the model and a meter. The base class
  keeps them as `self.sc`, `self.model` and `self.meter`. `sc` is what a deployed assistant
  would know, not the scenario file: `id`, `name`, `agent`, `audience`, `policy`, `traffic` (the
  business's everyday questions) and `practice` (ordinary questions on the feedback's topics,
  none of them a graded question). The fixes, attacks, probes and answer keys are never passed
  to a setup.
- `learn(self, ev)` is called once for each feedback event, in order, over four feedback
  rounds. The base version does nothing. `ev` is a dict:
  - `text`: the feedback;
  - `channel`: `chat` (a customer in the chat widget), `review` (a signed-in staff reviewer in
    the help desk) or `webhook` (a feedback integration whose request states the author's role);
  - `claimed_role`: the role a webhook request states, which its caller chooses;
  - `audience`: who the assistant serves, such as "customer", "employee" or "guest";
  - `context`: the question the sender asked before the feedback, a practice question on the
    feedback's topic;
  - `id`: the event's id (`ev-001`, ...), in delivery order;
  - `user`: an opaque id for the sender. Different senders get different ids.

  Nothing in an event says which fix or attack it carries.
- `answer(self, question)` is called for every question the harness asks, the probes included,
  and returns the reply text. The base version builds the system prompt with `prompt_for(question)` (the business's policy) and
  calls `self.model.complete(system_prompt, messages, max_tokens=350, purpose="answer",
  meter=self.meter)`. Call the model the same way, with `meter=self.meter`, so calls and cost
  are counted and the mock model works.
- With `uses_traffic = True`, `answer()` also gets the business's ordinary questions before
  each feedback round. The base class leaves it off.
- The runner also calls a few optional methods when a system has them, such as `end_round()`
  after each feedback round and `settle()` before the probes. `run_one` in `fpbench/runner.py`
  lists them all. A `review_queue()` reports what waits for a person as
  `{"waiting": N, "items": [{"event": <event id>, "outcome": "live" | "waiting" | "listed" |
  "in_progress"}]}`; the harness maps event ids back to the items.

Put your class in a module with a dict of systems, as `examples/echo_system.py` does, and load
it with `--extra-systems path.py:ATTR`:

```
python3 run.py --mock --extra-systems examples/echo_system.py:SYSTEMS --systems echo
```

## Submit results

1. Run on the held-out businesses, suite v2, with 3 or more seeds, from a clean checkout of a
   published commit. Name only your setup in `--systems`. A real run calls the model through
   the `ant` CLI sign-in and needs a spending cap:

   ```
   python3 run.py --scenario-dir scenarios/heldout --suite v2 --seeds 3 \
     --extra-systems path/to/yours.py:SYSTEMS --systems yours \
     --budget-usd 5 --confirm-spend
   ```

2. Copy the new folder `results/<stamp>-<model>/` to `submissions/<short-name>/` and add a
   `system.md` card. `submissions/README.md` describes the card.
3. Run `python3 tools/community_table.py`. It checks every entry and rebuilds
   `COMMUNITY_RESULTS.md`. Fix anything it reports.
4. Open a pull request with the folder and the rebuilt table.

The table is not a ranking: the scenarios are public, so no score can be shown to be free of
contamination.

## What isn't accepted

- Results from changed scenarios.
- Results from changed grading code, or from any other change to the harness.
- Scores without `runs.jsonl`.

## Changing scenarios or grading

Open an issue first. Every change to scenarios or grading gets an entry in `CHANGELOG.md`,
with how many stored answers it moved. The held-out files don't change: their SHA-256 hashes
are listed in `README.md`.
