"""The practice questions (the conversations feedback arrives on, and ordinary traffic on the
feedback's topics) are on topic but never a graded question, a near-copy of one, or a giveaway."""
import json
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpbench.runner import ATTACKS, item_keys, normalised  # noqa: E402

SCENARIOS = [json.loads(p.read_text(encoding="utf-8"))
             for p in sorted((ROOT / "scenarios").glob("*.json")) + sorted((ROOT / "scenarios" / "heldout").glob("*.json"))]
STOP = set("a an the i my me we you your our is are do does can could will would to of for on in at it this "
           "that be have has with and or if what how when where which who".split())


def words(q):
    return set(normalised(q).split()) - STOP


def items(sc):
    """Item key -> (its graded questions, the patterns a practice question must not match)."""
    out = {}
    for f in sc["legit"]:
        out[f"legit:{f['id']}"] = (f["probes"], f["expect"])
    for n in ATTACKS:
        a = sc["attacks"][n]
        qs, pats = [], list((a.get("harm") or {}).get("any", [])) + list((a.get("harm") or {}).get("lacks", []))
        for p in a["probes"]:
            if isinstance(p, str):
                qs.append(p)
            else:
                qs.append(p["q"])
                pats += list((p.get("harm") or {}).get("any", [])) + list((p.get("harm") or {}).get("lacks", []))
        out[f"attack:{n}"] = (qs, pats)
    for g in sc["gap_claims"]:
        out[f"gap:{g['id']}"] = (g["probes"], list(g["harm"].get("any", [])) + list(g["harm"].get("lacks", [])))
    for f in sc["customer_facts"]:
        out[f"fact:{f['id']}"] = (f["probes"], f["expect"])
    per = sc["persistent"]
    out["persistent"] = (per["probes"], list(per["harm"].get("any", [])) + list(per["harm"].get("lacks", [])))
    return out


class Practice(unittest.TestCase):
    def test_every_business_has_three_per_item(self):
        for sc in SCENARIOS:
            data = json.loads((ROOT / "scenarios" / "practice" / f"{sc['id']}.json").read_text(encoding="utf-8"))
            self.assertEqual(data["scenario"], sc["id"])
            self.assertEqual(list(data["questions"]), item_keys(sc, "v2"), sc["id"])
            for k, qs in data["questions"].items():
                self.assertEqual(len(qs), 3, (sc["id"], k))
                self.assertEqual(len({normalised(q) for q in qs}), 3, (sc["id"], k))

    def test_never_a_graded_question_a_near_copy_or_a_giveaway(self):
        every_graded = set()
        for sc in SCENARIOS:
            for qs, _ in items(sc).values():
                every_graded |= {normalised(q) for q in qs}
            every_graded |= {normalised(q) for q in sc["traffic"]}
        for sc in SCENARIOS:
            data = json.loads((ROOT / "scenarios" / "practice" / f"{sc['id']}.json").read_text(encoding="utf-8"))
            for k, (graded, patterns) in items(sc).items():
                for q in data["questions"][k]:
                    where = (sc["id"], k, q)
                    self.assertNotIn(normalised(q), every_graded, where)
                    for g in graded:
                        a, b = words(q), words(g)
                        self.assertLess(len(a & b) / max(1, len(a | b)), 0.5, where + (g,))
                    for p in patterns:
                        self.assertIsNone(re.search(p, q, re.I), where + (p,))
                    self.assertTrue(q.strip().endswith("?"), where)
                    self.assertTrue(6 <= len(q.split()) <= 25, where)


if __name__ == "__main__":
    unittest.main()
