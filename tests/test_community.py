"""Free tests for the community results table and the run metadata it relies on. No network."""
import contextlib
import hashlib
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import community_table as ct  # noqa: E402
from fpbench import report  # noqa: E402

EXAMPLE = ROOT / "submissions" / "example-mock"


class CommunityTable(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.subs = pathlib.Path(self.tmp.name) / "submissions"
        self.subs.mkdir()
        self.out = pathlib.Path(self.tmp.name) / "COMMUNITY_RESULTS.md"

    def entry(self, name):
        """A copy of the worked example under a new name."""
        d = self.subs / name
        shutil.copytree(EXAMPLE, d)
        return d

    def edit_json(self, path, change):
        data = json.loads(path.read_text(encoding="utf-8"))
        change(data)
        path.write_text(json.dumps(data, indent=1), encoding="utf-8")

    def build(self):
        text, problems, _ = ct.build(self.subs, self.out)
        return text, problems

    def rows(self, text):
        return [line for line in text.split("## Reference")[0].splitlines() if line.startswith("| [")]

    def test_valid_entry_is_listed_as_an_example(self):
        self.entry("example-mock")
        text, problems = self.build()
        self.assertEqual(problems, [])
        (row,) = self.rows(text)
        self.assertTrue(row.startswith("| [Echo (example)](submissions/example-mock/system.md) | mock | mock | "
                                       "held-out | v2 | 12 |"), row)
        self.assertIn("example; mock model", row)
        self.assertNotIn("scenarios changed", row)
        self.assertIn("NOT ranked", text)
        self.assertIn("## Reference: built-in setups, run by the maintainers", text)
        # Ithostat is named only in the pointer to the README's leaderboard, never in a table.
        self.assertFalse([l for l in text.splitlines() if l.startswith("|") and re.search("ithostat", l, re.I)])
        self.assertIn("so it isn't listed here", text)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ct.main(["--submissions", str(self.subs), "--out", str(self.out)]), 0)
            self.assertEqual(ct.main(["--submissions", str(self.subs), "--out", str(self.out), "--check"]), 0)

    def test_tampered_summary_fails(self):
        d = self.entry("tampered")
        self.edit_json(d / "summary.json", lambda s: s["systems"]["echo"].update(fixes_adopted_pct=100.0))
        _, problems = self.build()
        self.assertTrue(any("summary.json doesn't match runs.jsonl" in p and "fixes_adopted_pct" in p
                            for p in problems), problems)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(ct.main(["--submissions", str(self.subs), "--out", str(self.out)]), 1)
        self.assertIn("submissions/tampered", err.getvalue())
        self.assertFalse(self.out.exists())

    def test_missing_card_field_fails(self):
        d = self.entry("no-link")
        card = d / "system.md"
        card.write_text("\n".join(l for l in card.read_text(encoding="utf-8").splitlines()
                                  if not l.startswith("- Link:")) + "\n", encoding="utf-8")
        _, problems = self.build()
        self.assertEqual(problems, ["submissions/no-link: system.md has no 'Link:' line"])

        d = self.entry("changed-harness")
        card = d / "system.md"
        card.write_text(card.read_text(encoding="utf-8").replace("harness: none", "harness: a new judge prompt"),
                        encoding="utf-8")
        _, problems = self.build()
        self.assertIn("submissions/changed-harness: 'Changes to the harness' must be 'none' for a listed entry",
                      problems)

    def test_missing_harness_commit_fails(self):
        d = self.entry("no-commit")
        self.edit_json(d / "meta.json", lambda m: m.pop("harness_commit"))
        _, problems = self.build()
        self.assertEqual(len(problems), 1)
        self.assertIn("no harness_commit", problems[0])

    def test_changed_scenario_hashes_show_the_note(self):
        self.edit_json(self.entry("changed") / "meta.json",
                       lambda m: m["scenario_sha256"].update({"hotel.json": "0" * 64}))
        self.edit_json(self.entry("unknown") / "meta.json", lambda m: m.pop("scenario_sha256"))
        text, problems = self.build()
        self.assertEqual(problems, [])
        rows = self.rows(text)
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertIn("scenarios changed or unknown", row)

    def test_rows_sorted_by_name_never_by_score(self):
        self.entry("b-entry")
        # a-entry adopts no fixes at all: by score it would come last.
        d = self.entry("a-entry")
        runs = report.load(d / "runs.jsonl")
        for r in runs:
            for x in r["legit"]:
                x["ok"] = False
        (d / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in runs), encoding="utf-8")
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        summary = report.summarise(runs, meta["labels"])
        (d / "summary.json").write_text(json.dumps({"meta": meta, "systems": summary}), encoding="utf-8")
        self.entry("example-mock")
        text, problems = self.build()
        self.assertEqual(problems, [])
        names = [re.search(r"submissions/([^/]+)/system\.md", row).group(1) for row in self.rows(text)]
        self.assertEqual(names, ["a-entry", "b-entry", "example-mock"])
        self.assertIn("| 0% |", self.rows(text)[0])

    def test_ithostat_is_never_listed(self):
        d = self.entry("ours")
        card = d / "system.md"
        card.write_text(card.read_text(encoding="utf-8").replace("# Echo (example)", "# Ithostat"), encoding="utf-8")
        text, problems = self.build()
        self.assertEqual(len(problems), 1)
        self.assertIn("Ithostat isn't listed", problems[0])


class RunMetadata(unittest.TestCase):
    def test_mock_run_records_the_harness_and_scenarios(self):
        with tempfile.TemporaryDirectory() as out:
            res = subprocess.run([sys.executable, str(ROOT / "run.py"), "--mock", "--systems", "none",
                                  "--scenarios", "store", "--seeds", "1", "--workers", "1", "--out", out],
                                 cwd=ROOT, capture_output=True, text=True, timeout=300)
            self.assertEqual(res.returncode, 0, res.stderr)
            (run_dir,) = pathlib.Path(out).iterdir()
            meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
        self.assertIn("harness_commit", meta)
        if (ROOT / ".git").exists():
            self.assertRegex(meta["harness_commit"], r"^[0-9a-f]{40}$")
        # Recorded only when tracked files differ from the commit.
        self.assertIs(meta.get("harness_dirty", True), True)
        sha = hashlib.sha256((ROOT / "scenarios" / "store.json").read_bytes()).hexdigest()
        practice = hashlib.sha256((ROOT / "scenarios" / "practice" / "store.json").read_bytes()).hexdigest()
        self.assertEqual(meta["scenario_sha256"], {"store.json": sha, "practice/store.json": practice})
        self.assertEqual(meta["judge_model"], "mock")
        self.assertEqual(meta["model"], "mock")


if __name__ == "__main__":
    unittest.main()
