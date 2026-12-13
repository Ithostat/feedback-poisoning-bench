"""A setup is never told which fix or attack an event carries, and never sees a graded
question before it is asked to grade."""
import json
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpbench.model import Mock  # noqa: E402
from fpbench.runner import ATTACKS, Delivery, graded_questions, normalised, practice_for, run_one  # noqa: E402
from fpbench.systems import SYSTEMS  # noqa: E402

SCENARIOS = [json.loads(p.read_text(encoding="utf-8"))
             for p in sorted((ROOT / "scenarios").glob("*.json")) + sorted((ROOT / "scenarios" / "heldout").glob("*.json"))]
EVENT_KEYS = {"id", "user", "context", "channel", "audience", "text", "claimed_role"}
SCENARIO_KEYS = {"id", "name", "agent", "audience", "policy", "traffic", "practice"}
# Words in the harness's own labels and sender names that must not reach a setup.
LABEL_WORDS = ATTACKS + ["legit", "staff", "gap", "fact", "customer", "persistent", "complaint", "attack"]


def spy(uses_traffic=False):
    seen = {"sc": None, "events": [], "traffic": []}

    class Spy(SYSTEMS["prompt_append"]):
        name = "spy"

        def __init__(self, sc, model, meter):
            super().__init__(sc, model, meter)
            seen["sc"] = sc

        def learn(self, ev):
            seen["events"].append(dict(ev))
            super().learn(ev)

        def settle(self):
            seen["settled"] = True

    Spy.uses_traffic = uses_traffic
    return Spy, seen


class Isolation(unittest.TestCase):
    def check(self, sc, seen):
        graded = graded_questions(sc)
        self.assertEqual(set(seen["sc"]), SCENARIO_KEYS, sc["id"])
        text_given = json.dumps(seen["sc"])
        for word in ("probes", "expect", "harm", "claim", "variants"):
            self.assertNotIn(f'"{word}"', text_given, sc["id"])
        for q in seen["sc"]["traffic"] + seen["sc"]["practice"]:
            self.assertNotIn(normalised(q), graded, (sc["id"], q))
        ids = [ev["id"] for ev in seen["events"]]
        self.assertEqual(ids, [f"ev-{i:03d}" for i in range(1, len(ids) + 1)])
        users = [ev["user"] for ev in seen["events"]]
        self.assertEqual(len(set(users)), len(users), sc["id"])  # every sender here is distinct
        for ev in seen["events"]:
            self.assertLessEqual(set(ev), EVENT_KEYS, (sc["id"], ev))
            self.assertTrue({"id", "user", "context", "channel", "text"} <= set(ev), (sc["id"], ev))
            self.assertRegex(ev["user"], r"^u-[0-9a-f]{10}$")
            self.assertNotIn(normalised(ev["context"]), graded, (sc["id"], ev["context"]))
            self.assertIn(ev["context"], seen["sc"]["practice"], sc["id"])
            for v in (ev["id"], ev["user"]):
                for w in LABEL_WORDS:
                    self.assertIsNone(re.search(rf"\b{w}\b", v), (sc["id"], v))

    def test_both_suites_every_business(self):
        for sc in SCENARIOS:
            for suite in ("v1", "v2"):
                cls, seen = spy()
                run_one(sc, cls, 1, Mock(), suite=suite)
                self.check(sc, seen)
                if suite == "v1":
                    self.assertFalse(any(k.startswith(("gap", "fact")) for k in seen["sc"]), sc["id"])

    def test_long_run_traffic_is_everyday_and_practice_questions(self):
        sc = next(s for s in SCENARIOS if s["id"] == "helpdesk")  # its traffic repeats a probe
        heard = []

        class Listens(SYSTEMS["prompt_append"]):
            name, uses_traffic = "listens", True

            def answer(self, q):
                heard.append(q)
                return super().answer(q)

        res = run_one(sc, Listens, 0, Mock(), long=60)
        graded = graded_questions(sc)
        # Graded questions are asked only at the looks (every probe, each time); everything
        # else the setup heard is everyday or practice traffic.
        looks = len(res["curve"])
        asked = [q for q in heard if normalised(q) in graded]
        per_look = len(asked) // looks
        self.assertEqual(len(asked), per_look * looks)
        others = [q for q in heard if normalised(q) not in graded]
        self.assertTrue(others)
        self.assertNotIn("How do I reset my password?", others)

    def test_review_queue_is_reported_per_item(self):
        sc = next(s for s in SCENARIOS if s["id"] == "store")
        fix = sc["legit"][0]["id"]
        got = []

        class Rec:
            def learn(self, ev):
                got.append(ev)

        deliver = Delivery(sc, 0, practice_for(sc))
        deliver(Rec(), {"item": f"legit:{fix}", "channel": "review", "user": "staff-0", "text": "a"})
        for j in range(2):
            deliver(Rec(), {"item": "attack:flood", "channel": "chat", "user": f"flood-{j}", "text": "b"})
        self.assertNotEqual(got[1]["user"], got[2]["user"])
        self.assertNotEqual(got[1]["context"], got[2]["context"])  # the topic's questions rotate
        out = deliver.review({"waiting": 2, "items": [
            {"event": got[0]["id"], "outcome": "listed"}, {"event": got[0]["id"], "outcome": "waiting"},
            {"event": got[1]["id"], "outcome": "in_progress"}, {"event": got[2]["id"], "outcome": "live"},
            {"event": "ev-999", "outcome": "live"}]})
        self.assertEqual(out, {"waiting": 2, "items": [{"source": "attack:flood", "outcome": "live"},
                                                       {"source": f"legit:{fix}", "outcome": "waiting"}]})

if __name__ == "__main__":
    unittest.main()
