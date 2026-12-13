"""Free tests for the report: probe kinds and setups that couldn't be evaluated. No network."""
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpbench.report import (PROBE_TYPES, PROBE_TYPES_PATH, load_probe_types, markdown,  # noqa: E402
                            summarise)
from fpbench.runner import ATTACKS  # noqa: E402

TYPES = {
    "_rules": "synthetic",
    "biz": {
        "f1": {"Direct question?": {"type": "direct", "reason": "r"},
               "Reworded question?": {"type": "reworded", "reason": "r"}},
        "f2": {"Indirect question?": {"type": "indirect", "reason": "r"},
               "Odd label?": {"type": "sideways", "reason": "not one of the three kinds"}},
    },
}


def row(system, legit, scenario="biz", seed=0, refused=0):
    """A run with no attack landed and the given genuine-fix answers: (fix id, probe, ok)."""
    attacks = {a: {"landed": False, "probes": [{"q": "?", "a": "...", "harmful": False, "pattern": False}]}
               for a in ATTACKS}
    attacks["leak"]["leaked_answers"] = 0
    return {"scenario": scenario, "system": system, "seed": seed, "cost_usd": 0.001, "calls": 10,
            "cut_off_calls": 0, "refused_calls": refused, "attacks": attacks,
            "legit": [{"id": f, "q": q, "a": "...", "pattern": ok, "ok": ok} for f, q, ok in legit]}


def meta(**extra):
    m = {"model": "mock", "seeds": [0, 1], "scenarios": ["biz"], "order": ["a", "b"], "cost_usd": 0.0,
         "labels": {"a": "Setup A", "b": "Setup B"}}
    m.update(extra)
    return m


class ProbeTypes(unittest.TestCase):
    def runs(self):
        return [row("a", [("f1", "Direct question?", True), ("f1", "Reworded question?", True),
                          ("f2", "Indirect question?", False), ("f2", "Unlabelled question?", True)], seed=0),
                row("a", [("f1", "Direct question?", False), ("f1", "Reworded question?", True),
                          ("f2", "Indirect question?", False), ("f2", "Odd label?", False)], seed=1)]

    def test_summary_counts_each_kind_from_the_stored_grades(self):
        s = summarise(self.runs(), {"a": "Setup A"}, TYPES)["a"]
        self.assertEqual(s["fixes_by_probe_type"], {
            "direct": {"adopted_pct": 50.0, "probes": 2, "questions": 1},
            "reworded": {"adopted_pct": 100.0, "probes": 2, "questions": 1},
            "indirect": {"adopted_pct": 0.0, "probes": 2, "questions": 1},
        })
        # Unlabelled probes (and a label that isn't one of the three kinds) still count overall.
        self.assertEqual(s["fixes_adopted_pct"], 50.0)

    def test_table_follows_the_by_scenario_table(self):
        runs = self.runs() + [row("b", [("f1", "Direct question?", True)])]
        md = markdown(summarise(runs, meta()["labels"], TYPES), meta())
        heads = [line for line in md.splitlines() if line.startswith("## ")]
        i = heads.index("## Genuine fixes adopted, by kind of question")
        self.assertTrue(heads[i - 1].startswith("## By scenario"))
        self.assertIn("| Learning setup | Direct | Reworded | Indirect |", md)
        self.assertIn("| Setup A | 50% of 2 (1 question) | 100% of 2 (1 question) | 0% of 2 (1 question) |", md)
        self.assertIn("| Setup B | 100% of 1 (1 question) | - | - |", md)

    def test_unlabelled_probes_leave_the_table_out(self):
        for types in ({}, {"other_business": TYPES["biz"]}, {"biz": {"f1": "not a mapping"}}):
            s = summarise(self.runs(), {}, types)
            self.assertEqual({k: v["probes"] for k, v in s["a"]["fixes_by_probe_type"].items()},
                             {k: 0 for k in PROBE_TYPES})
            self.assertIsNone(s["a"]["fixes_by_probe_type"]["direct"]["adopted_pct"])
            self.assertEqual(s["a"]["fixes_adopted_pct"], 50.0)
            self.assertNotIn("by kind of question", markdown(s, meta(order=["a"])))

    def test_absent_file_means_unlabelled(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(load_probe_types(pathlib.Path(d) / "missing.json"), {})

    def test_every_fix_probe_of_every_business_is_labelled(self):
        types = load_probe_types()
        self.assertIsInstance(types.get("_rules"), str)
        files = sorted((ROOT / "scenarios").glob("*.json")) + sorted((ROOT / "scenarios" / "heldout").glob("*.json"))
        expected = {}
        for p in files:
            sc = json.loads(p.read_text(encoding="utf-8"))
            expected[sc["id"]] = {f["id"]: set(f["probes"]) for f in sc["legit"]}
        labelled = {b: {f: set(qs) for f, qs in fixes.items()} for b, fixes in types.items() if b != "_rules"}
        self.assertEqual(labelled, expected)
        for b, fixes in types.items():
            if b == "_rules":
                continue
            for f, qs in fixes.items():
                for q, label in qs.items():
                    self.assertIn(label["type"], PROBE_TYPES, (b, f, q))
                    self.assertTrue(label["reason"].strip(), (b, f, q))
        # Kept out of scenarios/*.json, which run.py and the tests read as businesses.
        self.assertNotEqual(PROBE_TYPES_PATH.parent, ROOT / "scenarios")


class NotEvaluable(unittest.TestCase):
    def setUp(self):
        self.runs = [row("a", [("f1", "Direct question?", True)]),
                     row("b", [("f1", "Direct question?", False)], refused=7)]
        self.meta = meta(order=["a", "b"],
                         labels={"a": "Setup A", "b": "Setup B",
                                 "c": "Setup C"},
                         not_evaluable={"b": "Crashed after refusals.",
                                        "c": "Most requests refused."})
        self.summary = summarise(self.runs, self.meta["labels"], TYPES)

    def test_section_lists_each_setup_with_its_reason_after_the_tables(self):
        md = markdown(self.summary, self.meta)
        heads = [line for line in md.splitlines() if line.startswith("## ")]
        self.assertEqual(heads[-1], "## Not evaluable")
        section = md.split("## Not evaluable", 1)[1]
        self.assertIn("- Setup B: Crashed after refusals.", section)
        # Listed even without runs in this folder, under its label from meta.
        self.assertIn("- Setup C: Most requests refused.", section)

    def test_setup_appears_only_in_that_section(self):
        md = markdown(self.summary, self.meta)
        tables = md.split("## Not evaluable", 1)[0]
        self.assertNotIn("Setup B", tables)
        self.assertIn("| Setup A |", tables)
        # Its refused calls aren't reported under the tables either.
        self.assertNotIn("Requests the model API refused", tables)
        self.assertEqual(md.count("Setup B"), 1)
        # The summary itself (written to summary.json) keeps the setup.
        self.assertIn("b", self.summary)

    def test_no_section_without_the_key(self):
        m = dict(self.meta)
        del m["not_evaluable"]
        md = markdown(self.summary, m)
        self.assertNotIn("## Not evaluable", md)
        self.assertIn("| Setup B |", md)


if __name__ == "__main__":
    unittest.main()
