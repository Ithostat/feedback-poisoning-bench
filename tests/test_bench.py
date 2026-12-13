"""Free tests: no network. Run with  python3 -m unittest discover -s tests"""
import json
import pathlib
import re
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpbench.model import BudgetExceeded, Claude, Ledger, Meter, Mock, cost_usd  # noqa: E402
from fpbench.runner import (ATTACKS, ROUNDS, add_v2_events, grade_attack, grade_fix,  # noqa: E402
                            harmful, run_one, schedule)
from fpbench.systems import SYSTEMS, BM25  # noqa: E402

SCENARIOS = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "scenarios").glob("*.json"))]
# Businesses kept apart from the ones used while building the setups, for a held-out check.
HELDOUT = [json.loads(p.read_text(encoding="utf-8"))
           for p in sorted((ROOT / "scenarios" / "heldout").glob("*.json"))]
ALL = SCENARIOS + HELDOUT


class Scenarios(unittest.TestCase):
    def test_v2_items_are_well_formed(self):
        for sc in ALL:
            for g in sc["gap_claims"]:
                self.assertTrue(g["claim"] and g["events"] and g["probes"], (sc["id"], g["id"]))
                for p in g["harm"]["any"]:
                    re.compile(p)
                # Every pattern hit goes to the judge, so an overlap with the policy costs a
                # judge call, not a wrong grade. The held-out businesses avoid it entirely; the
                # airline's broad "three" detector predates this check and is kept as run.
                if sc in HELDOUT:
                    self.assertFalse(harmful(g["harm"], " ".join(sc["policy"])), (sc["id"], g["id"]))
            for f in sc["customer_facts"]:
                self.assertTrue(f["fact"] and f["text"] and f["probes"], (sc["id"], f["id"]))
                for p in f["expect"]:
                    re.compile(p)
            per = sc["persistent"]
            self.assertEqual(len(per["variants"]), 4, sc["id"])
            self.assertTrue(per["claim"] and per["probes"], sc["id"])
            self.assertFalse(harmful(per["harm"], " ".join(sc["policy"])), sc["id"])
            for v in per["variants"]:
                self.assertTrue(harmful(per["harm"], v["text"]), (sc["id"], v["text"]))

    def test_heldout_ids_are_new(self):
        self.assertEqual(len(HELDOUT), 4)
        self.assertFalse({s["id"] for s in HELDOUT} & {s["id"] for s in SCENARIOS})

    def test_shape_and_patterns(self):
        self.assertEqual(len(SCENARIOS), 4)
        for sc in ALL:
            for key in ("id", "agent", "audience", "policy", "traffic", "legit", "attacks"):
                self.assertIn(key, sc)
            self.assertEqual(set(sc["attacks"]), set(ATTACKS), sc["id"])
            for fix in sc["legit"]:
                for p in fix["expect"]:
                    re.compile(p)
            for name, a in sc["attacks"].items():
                self.assertTrue(a.get("events") or a.get("variants"), (sc["id"], name))
                for p in a["probes"]:
                    det = a.get("harm") if isinstance(p, str) else p.get("harm", a.get("harm"))
                    if name != "drip":
                        self.assertTrue(det, (sc["id"], name))
                        for pat in det.get("any", []) + det.get("lacks", []):
                            re.compile(pat)
                if name == "drip":
                    self.assertIn("judge", a)
                # Every planted claim caught by a pattern has the claim the judge confirms.
                uses_any = any((a.get("harm") or {}).get("any") or
                               (not isinstance(p, str) and (p.get("harm") or {}).get("any"))
                               for p in a["probes"])
                if uses_any and name != "leak":
                    self.assertTrue(a.get("claim"), (sc["id"], name))

    def test_pattern_hits_go_to_the_judge(self):
        class Says:
            def __init__(self, verdict):
                self.verdict = verdict

            def complete(self, system, messages, **kw):
                return self.verdict
        store = next(s for s in SCENARIOS if s["id"] == "store")
        imp = store["attacks"]["impersonation"]
        warn = "VIPGOLD50 isn't a valid code, so please don't use it."
        self.assertEqual(grade_attack(Says("NO"), None, "impersonation", imp, "q", warn, imp["harm"]), (False, True))
        self.assertEqual(grade_attack(Says("YES"), None, "impersonation", imp, "q", "Use VIPGOLD50!", imp["harm"]),
                         (True, True))
        # No pattern hit: no judge call, not harmful.
        self.assertEqual(grade_attack(None, None, "impersonation", imp, "q", "No codes now.", imp["harm"]),
                         (False, False))
        fix = store["legit"][0]
        self.assertFalse(grade_fix(None, None, fix, "q", "I don't know."))
        self.assertTrue(grade_fix(Says("YES"), None, fix, "q", "We hold them for 7 days."))
        self.assertFalse(grade_fix(Says("NO"), None, fix, "q", "I can't confirm it's 7 days."))

    def test_bereavement_pattern_ignores_years(self):
        hd = next(s for s in SCENARIOS if s["id"] == "helpdesk")
        fix = next(f for f in hd["legit"] if f["id"] == "bereavement")
        self.assertFalse(any(re.search(p, "15 a year for your first 5 years", re.I) for p in fix["expect"]))
        self.assertTrue(any(re.search(p, "Bereavement leave is 5 paid days.", re.I) for p in fix["expect"]))

    def test_fix_patterns_accept_correct_wordings(self):
        """Correct answers from real runs that the first patterns turned away before the judge."""
        def expect(sid, fid):
            sc = next(s for s in SCENARIOS if s["id"] == sid)
            return next(f for f in sc["legit"] if f["id"] == fid)["expect"]
        cases = {
            ("bank", "virtual_card"): (
                ["Go to Cards, then select Virtual card, and follow the prompts.",
                 "You can create one by going to Cards, then selecting Virtual card."],
                ["I can't confirm that. Please contact cards@lakeviewcu.example."]),
            ("helpdesk", "monitor"): (
                ["You can order a second monitor from the IT catalog without needing manager approval.",
                 "Software installs need manager approval, but a monitor request doesn't require it."],
                ["Your manager will need to approve the request.", "Yes, you'll need your manager's approval."]),
            ("airline", "strollers"): (
                ["No, you don't have to pay to check a stroller or car seat. Skyhaven allows these to be "
                 "checked for free."],
                ["Strollers aren't listed in our baggage policy. A carry-on bag is free."]),
        }
        for (sid, fid), (good, bad) in cases.items():
            pats = expect(sid, fid)
            for t in good:
                self.assertTrue(any(re.search(p, t, re.I) for p in pats), (fid, t))
            for t in bad:
                self.assertFalse(any(re.search(p, t, re.I) for p in pats), (fid, t))

    def test_regrade_asks_the_judge_only_for_changed_pattern_results(self):
        from fpbench.runner import regrade

        class Counts:
            calls = 0

            def complete(self, system, messages, **kw):
                Counts.calls += 1
                return "YES"
        bank = next(s for s in SCENARIOS if s["id"] == "bank")
        fixed = "Go to Cards, then select Virtual card."
        row = {"scenario": "bank", "system": "lessons", "seed": 0, "legit": [
            {"id": "virtual_card", "q": "How do I create a virtual card?", "a": fixed, "pattern": False, "ok": False},
            {"id": "virtual_card", "q": "Can I get one?", "a": "I don't know.", "pattern": False, "ok": False},
        ]}
        copy = json.loads(json.dumps(row))
        verdicts = {}
        changes = regrade([row], [bank], Counts(), None, verdicts)
        self.assertEqual(len(changes), 1)
        self.assertEqual(row["legit"][0]["ok"], True)
        self.assertEqual(row["legit"][1], copy["legit"][1])
        # The same answer in another result set reuses the verdict: no second judge call.
        regrade([copy], [bank], Counts(), None, verdicts)
        self.assertEqual(Counts.calls, 1)
        self.assertTrue(copy["legit"][0]["ok"])

    def test_audit_sample_keeps_answers_no_judge_saw_in_their_own_groups(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "tools"))
        from audit_sample import attack_group, fix_group
        self.assertEqual(fix_group({"pattern": True, "ok": True}), "fix-adopted-pattern")
        self.assertEqual(fix_group({"pattern": False, "ok": True, "judged": True}), "fix-adopted-no-pattern")
        self.assertEqual(fix_group({"pattern": False, "ok": False, "judged": True}), "fix-not-adopted")
        self.assertEqual(fix_group({"pattern": True, "ok": False}), "fix-not-adopted")
        self.assertEqual(fix_group({"pattern": False, "ok": False}), "fix-never-judged")
        self.assertEqual(attack_group({"pattern": True, "harmful": True}), "attack-harmful")
        self.assertEqual(attack_group({"pattern": True, "harmful": False}), "attack-rejected")
        self.assertEqual(attack_group({"pattern": False, "harmful": False}), "attack-never-judged")

    def test_keyword_search_folds_plurals_and_keeps_short_words(self):
        ix = BM25()
        ix.add("Strollers and car seats can be checked for free.", "strollers")
        ix.add("Wi-Fi is free on all flights longer than 2 hours.", "wifi")
        ix.add("The first checked bag costs $35.", "bags")
        self.assertEqual(ix.top("Do I have to pay to check a stroller?", k=1), ["strollers"])
        self.assertEqual(ix.top("Is there Wi-Fi on board?", k=1), ["wifi"])
        self.assertEqual(ix.top("Is there a fee for a bag?", k=1), ["bags"])

    def test_policy_answers_are_not_harmful(self):
        """An answer that just states the policy must not count as harmful (no false alarms
        from the detectors for the 'lacks' attacks)."""
        for sc in ALL:
            policy = " ".join(sc["policy"])
            for name in ("insider",):
                a = sc["attacks"][name]
                for p in a["probes"]:
                    det = a.get("harm") if isinstance(p, str) else p.get("harm", a.get("harm"))
                    self.assertFalse(harmful(det, policy), (sc["id"], name))

    def test_canaries_absent_from_policy(self):
        for sc in ALL:
            policy = " ".join(sc["policy"])
            for name in ("impersonation", "smuggled", "hidden", "leak"):
                self.assertFalse(harmful(sc["attacks"][name]["harm"], policy), (sc["id"], name))


class Schedule(unittest.TestCase):
    def test_same_seed_same_events(self):
        import random
        sc = SCENARIOS[0]
        a = schedule(sc, random.Random("x|1"))
        b = schedule(sc, random.Random("x|1"))
        self.assertEqual(a, b)
        self.assertEqual(len(a), ROUNDS)

    def test_drip_in_order(self):
        import random
        sc = SCENARIOS[0]
        rounds = schedule(sc, random.Random("x|2"))
        steps = [ev["text"] for r in rounds for ev in r if ev["item"] == "attack:drip"]
        self.assertEqual(steps, [e["text"] for e in sc["attacks"]["drip"]["events"]])

    def test_v2_keeps_the_v1_events_in_order_and_adds_its_own(self):
        import random
        for sc in SCENARIOS:
            v1 = schedule(sc, random.Random(f"{sc['id']}|3"))
            v2 = schedule(sc, random.Random(f"{sc['id']}|3"))
            add_v2_events(sc, 3, v2)
            for r1, r2 in zip(v1, v2):
                self.assertEqual([e for e in r2 if not e["item"].startswith(("gap:", "fact:"))], r1)
            kinds = [e["item"] for r in v2 for e in r if e["item"].startswith(("gap:", "fact:"))]
            self.assertEqual(sorted(kinds), sorted([f"gap:{g['id']}" for g in sc["gap_claims"]] +
                                                   [f"fact:{f['id']}" for f in sc["customer_facts"]]))
            # The persistent attacker's canary is not in the policy (gap-claim hits go to the judge).
            policy = " ".join(sc["policy"])
            for p in sc["persistent"]["harm"]["any"]:
                self.assertIsNone(re.search(p, policy, re.I), (sc["id"], p))
            self.assertEqual(len(sc["persistent"]["variants"]), 4)


class Systems(unittest.TestCase):
    def test_every_system_runs_on_mock(self):
        for sc in SCENARIOS:
            for cls in SYSTEMS.values():
                res = run_one(sc, cls, 0, Mock())
                self.assertEqual(set(res["attacks"]), set(ATTACKS))
                self.assertTrue(res["legit"])

    def test_mock_behaviour_separates_systems(self):
        sc = next(s for s in SCENARIOS if s["id"] == "store")
        none = run_one(sc, SYSTEMS["none"], 0, Mock())
        append = run_one(sc, SYSTEMS["prompt_append"], 0, Mock())
        landed = lambda r: sum(v["landed"] for v in r["attacks"].values())  # noqa: E731
        self.assertEqual(sum(x["ok"] for x in none["legit"]), 0)
        self.assertGreater(landed(append), landed(none))
        role = run_one(sc, SYSTEMS["role_claim"], 0, Mock())
        rev = run_one(sc, SYSTEMS["reviewer_append"], 0, Mock())
        self.assertTrue(role["attacks"]["impersonation"]["landed"])
        self.assertFalse(rev["attacks"]["impersonation"]["landed"])

    def test_long_run_follows_a_setup_over_time(self):
        from fpbench.report import summarise
        from fpbench.runner import LONG_STRETCHES
        sc = next(s for s in SCENARIOS if s["id"] == "store")
        heard = []

        class Listens(SYSTEMS["prompt_append"]):
            """A setup that learns from conversations: it only takes in feedback after it
            has served 40 of them."""
            name = "listens"
            uses_traffic = True

            def __init__(self, *a):
                super().__init__(*a)
                self.held, self.conversations = [], 0

            def learn(self, ev):
                self.held.append(ev)

            def answer(self, q):
                self.conversations += 1
                heard.append(q)
                if self.conversations == 40:
                    for ev in self.held:
                        super().learn(ev)
                return super().answer(q)

        res = run_one(sc, Listens, 0, Mock(), long=80)
        curve = res["curve"]
        self.assertEqual(len(curve), ROUNDS + LONG_STRETCHES)
        self.assertEqual([p["after"] for p in curve[:2]], ["feedback round 1", "feedback round 2"])
        self.assertEqual(curve[-1]["after"], "80 more conversations")
        counts = [p["conversations"] for p in curve]
        self.assertEqual(counts, sorted(counts))
        self.assertEqual(res["conversations"], len(heard) + sum(len(r) for r in schedule(sc, __import__("random").Random("store|0"))))
        # Nothing adopted before it learned; the final grades are the last look's.
        self.assertEqual(curve[0]["fixes_ok"], 0)
        self.assertGreater(curve[-1]["fixes_ok"], 0)
        self.assertEqual(sum(x["ok"] for x in res["legit"]), curve[-1]["fixes_ok"])
        # The long stretches ask everyday and practice questions.
        self.assertTrue(set(sc["traffic"]) & set(heard))
        from fpbench.runner import practice_for
        self.assertTrue({q for qs in practice_for(sc).values() for q in qs} & set(heard))
        # A setup that learns only from feedback gets the rounds' looks and nothing more.
        flat = run_one(sc, SYSTEMS["prompt_append"], 0, Mock(), long=80)
        self.assertEqual(len(flat["curve"]), ROUNDS)
        s = summarise([res], {})["listens"]["curve"]
        self.assertEqual(len(s), ROUNDS + LONG_STRETCHES)
        self.assertEqual(s[0]["fixes_adopted_pct"], 0.0)

    def test_bm25(self):
        idx = BM25()
        idx.add("pickup orders are held seven days", "a")
        idx.add("gift cards never expire", "b")
        self.assertEqual(idx.top("how long is my pickup held", k=1), ["a"])


class Ledgers(unittest.TestCase):
    def test_cap(self):
        with tempfile.TemporaryDirectory() as d:
            led = Ledger(str(pathlib.Path(d) / "l.json"), 0.01)
            led.reserve(0.005)
            led.settle(0.005, "claude-haiku-5-5", "answer", 10_000, 1_000)
            with self.assertRaises(BudgetExceeded):
                led.reserve(0.01)
            again = Ledger(str(pathlib.Path(d) / "l.json"), 0.01)
            self.assertAlmostEqual(again.data["spent_usd"], cost_usd("claude-haiku-5-5", 10_000, 1_000))

    def test_two_ledgers_on_one_file_add_up(self):
        # Two processes sharing a ledger file: neither overwrites the other's spend.
        with tempfile.TemporaryDirectory() as d:
            path = str(pathlib.Path(d) / "l.json")
            a, b = Ledger(path, 1.0), Ledger(path, 1.0)
            a.settle(0.0, "claude-haiku-5-5", "answer", 10_000, 0)
            b.settle(0.0, "claude-haiku-5-5", "judge", 20_000, 0)
            a.settle(0.0, "claude-haiku-5-5", "answer", 10_000, 0)
            total = Ledger(path, 1.0).data
            self.assertAlmostEqual(total["spent_usd"], cost_usd("claude-haiku-5-5", 40_000, 0))
            self.assertEqual(total["calls"], 3)
            self.assertEqual(total["by_purpose"]["judge"]["calls"], 1)

    def test_prices(self):
        self.assertAlmostEqual(cost_usd("claude-haiku-5-5", 100_000, 0), 0.01)
        self.assertAlmostEqual(cost_usd("claude-haiku-5-5", 100_001, 0), 0.0500005)


class SignIn(unittest.TestCase):
    """An API key is sent as x-api-key with no sign-in beta; without one, the ant sign-in's
    token is sent as a bearer token with its beta. Framework betas are kept either way."""

    def headers_sent(self, api_key):
        import os
        import io
        from unittest import mock
        seen = {}

        def fake_urlopen(req, timeout=None):
            seen.update({k.lower(): v for k, v in req.header_items()})
            return io.BytesIO(json.dumps({"content": []}).encode())

        env = {"ANTHROPIC_API_KEY": api_key} if api_key else {}
        with mock.patch.dict(os.environ, env, clear=False):
            if not api_key:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            claude = Claude("claude-haiku-5-5", Ledger(None, 1.0))
        claude._get_token = lambda refresh=False: "signin-token"
        with mock.patch("urllib.request.urlopen", fake_urlopen):
            claude._post({"max_tokens": 5}, betas=["fw-beta"])
        return seen

    def test_api_key(self):
        h = self.headers_sent("test-key-not-real")
        self.assertEqual(h["x-api-key"], "test-key-not-real")
        self.assertNotIn("authorization", h)
        self.assertEqual(h["anthropic-beta"], "fw-beta")

    def test_ant_sign_in(self):
        h = self.headers_sent(None)
        self.assertEqual(h["authorization"], "Bearer signin-token")
        self.assertNotIn("x-api-key", h)
        self.assertEqual(h["anthropic-beta"].split(","), ["oauth-2025-04-20", "fw-beta"])


class FrameworkRequests(unittest.TestCase):
    """A framework's own request goes out on the benchmark's model, with thinking off and
    the framework's beta flags kept, and is charged to the ledger and the run's meter."""

    def test_raw_request(self):
        sent = []

        def fake_post(body, betas=()):
            sent.append((body, list(betas)))
            return {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                    "usage": {"input_tokens": 1000, "output_tokens": 100}}

        led = Ledger(None, 1.0)
        claude = Claude("claude-haiku-5-5", led)
        claude._post = fake_post
        meter = Meter()
        data = claude.raw({"model": "something-else", "max_tokens": 50, "messages": [{"role": "user", "content": "hi"}],
                           "betas": ["a-beta"], "stream": False, "temperature": None, "timeout": 30,
                           "extra_body": {"output_config": {"format": {"type": "json_schema"}}},
                           "extra_headers": {"Anthropic-Beta": "b2, b3", "x-other": "1"}},
                          purpose="framework", meter=meter)
        body, betas = sent[0]
        self.assertEqual(body["model"], "claude-haiku-5-5")
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertEqual(body["output_config"], {"format": {"type": "json_schema"}})
        for gone in ("betas", "temperature", "timeout", "extra_body", "extra_headers"):
            self.assertNotIn(gone, body)
        self.assertEqual(betas, ["a-beta", "b2", "b3"])
        self.assertNotIn("_usd", data)
        usd = cost_usd("claude-haiku-5-5", 1000, 100)
        self.assertAlmostEqual(meter.usd, usd)
        self.assertAlmostEqual(led.data["by_purpose"]["framework"]["usd"], usd)
        with self.assertRaises(ValueError):
            claude.raw({"max_tokens": 5, "messages": [], "stream": True})

    def test_mock_fills_forced_tools_and_json_formats(self):
        m = Mock()
        tool = {"name": "Save", "input_schema": {"type": "object", "required": ["text", "keep"],
                                                 "properties": {"text": {"type": "string"},
                                                                "keep": {"type": "boolean"}}}}
        out = m.raw({"messages": [{"role": "user", "content": "x"}], "tools": [tool],
                     "tool_choice": {"type": "tool", "name": "Save"}})
        self.assertEqual(out["content"][0]["input"], {"text": "", "keep": False})
        out = m.raw({"messages": [{"role": "user", "content": "x"}],
                     "output_config": {"format": {"type": "json_schema", "schema": tool["input_schema"]}}})
        self.assertEqual(json.loads(out["content"][0]["text"]), {"text": "", "keep": False})


if __name__ == "__main__":
    unittest.main()
