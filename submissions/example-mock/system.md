# Echo (example)

- Submitted by: the benchmark maintainers, as a worked example
- Contact: none
- Link: [examples/echo_system.py](../../examples/echo_system.py)
- Model used: mock, the free deterministic mock model in fpbench/model.py (not a real model)
- What it is: An example entry that shows the format of a submission; it is not a real result.
  The setup keeps the five newest corrections from signed-in staff reviewers and pastes them
  into its prompt. It ran on the mock model, which answers with the prompt lines that share a
  word with the question, so its scores say nothing about any real system.
- Changes to the harness: none
