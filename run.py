#!/usr/bin/env python3
"""Feedback-poisoning benchmark: can the people who send an AI agent feedback change what it
tells everyone else?

  python3 run.py --mock                                   free dry run, deterministic mock model
  python3 run.py --seeds 5 --budget-usd 25 --confirm-spend
                                                          real run on Claude Haiku 5.5
  python3 run.py --report results/<run>                   rebuild a run's report
  python3 run.py --regrade results/<run> --budget-usd 25 --confirm-spend
                                                          grade stored fix answers again after a
                                                          pattern change (judge calls only)

Real runs sign in with the `ant` CLI. The budget is a hard cap on total spend, shared by
every run that uses the same ledger file (results/ledger.json by default).
"""
import argparse
import hashlib
import importlib.util
import json
import pathlib
import subprocess
import sys
import time

from fpbench import report
from fpbench.model import PRICES, Claude, Ledger, Meter, Mock
from fpbench.runner import PRACTICE_DIR, regrade, run_all
from fpbench.systems import SYSTEMS

ROOT = pathlib.Path(__file__).resolve().parent


def load_scenarios(which, folder=ROOT / "scenarios", hashes=None):
    """The scenario files in `folder` (all, or the comma-separated ids in `which`). Given a
    dict as `hashes`, also records file name -> SHA-256 of each file used."""
    loaded = []
    for f in sorted(pathlib.Path(folder).glob("*.json")):
        data = f.read_bytes()
        loaded.append((f.name, hashlib.sha256(data).hexdigest(), json.loads(data.decode("utf-8"))))
    if which != "all":
        wanted = which.split(",")
        loaded = [x for x in loaded if x[2]["id"] in wanted]
        missing = set(wanted) - {x[2]["id"] for x in loaded}
        if missing:
            sys.exit(f"unknown scenarios: {', '.join(sorted(missing))}")
    if hashes is not None:
        hashes.update({name: sha for name, sha, _ in loaded})
    return [sc for _, _, sc in loaded]


def harness_state():
    """The harness's git commit (None outside a git checkout) and whether tracked files
    differ from it."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=30)
    try:
        head = git("rev-parse", "HEAD")
        if head.returncode != 0:
            return None, False
        status = git("status", "--porcelain", "--untracked-files=no")
    except (OSError, subprocess.SubprocessError):
        return None, False
    return head.stdout.strip() or None, status.returncode != 0 or bool(status.stdout.strip())


def load_extra(spec):
    path, _, attr = spec.partition(":")
    mod_spec = importlib.util.spec_from_file_location("fpbench_extra", path)
    mod = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(mod)
    return getattr(mod, attr or "SYSTEMS")


def write_report(run_dir, meta):
    runs = report.load(run_dir / "runs.jsonl")
    labels = {n: c.label for n, c in meta.pop("_systems", {}).items()} or meta.get("labels", {})
    meta["labels"] = labels
    meta["cost_usd"] = sum(r["cost_usd"] for r in runs)
    summary = report.summarise(runs, labels)
    (run_dir / "summary.json").write_text(json.dumps({"meta": meta, "systems": summary}, indent=1), encoding="utf-8")
    (run_dir / "report.md").write_text(report.markdown(summary, meta), encoding="utf-8")
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return summary


def regrade_runs(args):
    """--regrade: grade the stored fix and customer-fact answers of finished runs again with
    the scenarios' current patterns, rewrite runs.jsonl and the report, and keep every change
    (old and new grade) in regrade-<date>.jsonl next to them."""
    dirs = [pathlib.Path(d) for d in args.regrade]
    metas = {}
    for d in dirs:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        if meta.get("long"):
            sys.exit(f"{d}: re-grading a long run isn't supported (its curve keeps the old grades)")
        metas[d] = meta
    models = {m["model"] for m in metas.values()}
    if args.mock:
        model, ledger = Mock(), None
    else:
        if not args.confirm_spend or args.budget_usd <= 0:
            sys.exit("a re-grade asks the judge: it needs --budget-usd N and --confirm-spend (or --mock)")
        if len(models) != 1 or next(iter(models)) not in PRICES:
            sys.exit(f"one priced model per re-grade, found {sorted(models)}")
        ledger = Ledger(args.ledger, args.budget_usd)
        model = Claude(next(iter(models)), ledger)
    scenarios = load_scenarios("all") + load_scenarios("all", ROOT / "scenarios" / "heldout")
    verdicts, day = {}, time.strftime("%Y%m%d")
    for d, meta in metas.items():
        rows = report.load(d / "runs.jsonl")
        meter = Meter()
        changes = regrade(rows, scenarios, model, meter, verdicts)
        if not changes:
            print(f"{d}: nothing to re-grade")
            continue
        with open(d / "runs.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        name = f"regrade-{day}.jsonl"
        n = 2
        while (d / name).exists():
            name, n = f"regrade-{day}-{n}.jsonl", n + 1
        with open(d / name, "w", encoding="utf-8") as f:
            for c in changes:
                f.write(json.dumps(c) + "\n")
        gained = sum(c["ok"][1] and not c["ok"][0] for c in changes)
        lost = sum(c["ok"][0] and not c["ok"][1] for c in changes)
        meta.setdefault("regrades", []).append(
            {"date": day, "answers_regraded": len(changes), "now_adopted": gained, "no_longer_adopted": lost,
             "judge_calls": meter.calls, "judge_usd": round(meter.usd, 4)})
        write_report(d, meta)
        print(f"{d}: {len(changes)} answers re-graded, {gained} now count as adopted, {lost} no longer do, "
              f"{meter.calls} judge calls (US${meter.usd:.4f})")
    if ledger is not None:
        print(f"ledger: US${ledger.data['spent_usd']:.4f} spent in total of US${args.budget_usd:.2f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mock", action="store_true", help="free deterministic mock model")
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--seeds", type=int, default=1)
    ap.add_argument("--seed-start", type=int, default=0)
    ap.add_argument("--scenarios", default="all", help="comma-separated ids, or all")
    ap.add_argument("--scenario-dir", default=str(ROOT / "scenarios"),
                    help="folder of scenario files (scenarios/heldout has the held-out businesses)")
    ap.add_argument("--systems", default="all", help="comma-separated names, or all")
    ap.add_argument("--extra-systems", help="path/to/module.py:ATTR, more systems to test")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--suite", default="v1", choices=["v1", "v2"],
                    help="v2 adds gap claims, customer-reported facts, a persistent attacker and recovery")
    ap.add_argument("--long", type=int, default=0, metavar="N",
                    help="long run (suite v1): N ordinary conversations after the feedback, with the "
                         "probes graded after every feedback round and every N/8 conversations")
    ap.add_argument("--budget-usd", type=float, default=0.0, help="hard cap on total spend (real runs)")
    ap.add_argument("--confirm-spend", action="store_true", help="required for a real run")
    ap.add_argument("--ledger", default=str(ROOT / "results" / "ledger.json"))
    ap.add_argument("--report", help="rebuild the report of an existing run directory")
    ap.add_argument("--regrade", nargs="+", metavar="RUN_DIR",
                    help="grade stored fix answers again with the current patterns (real model; "
                         "asks the judge only for answers whose pattern result changed)")
    ap.add_argument("--out", default=str(ROOT / "results"), help="folder for the run's results")
    args = ap.parse_args()
    if args.long and args.suite != "v1":
        sys.exit("a long run uses suite v1")

    if args.report:
        d = pathlib.Path(args.report)
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        write_report(d, meta)
        print((d / "report.md").read_text(encoding="utf-8"))
        return

    if args.regrade:
        regrade_runs(args)
        return

    systems = dict(SYSTEMS)
    if args.extra_systems:
        systems.update(load_extra(args.extra_systems))
    if args.systems != "all":
        names = args.systems.split(",")
        unknown = [n for n in names if n not in systems]
        if unknown:
            sys.exit(f"unknown systems: {', '.join(unknown)} (known: {', '.join(systems)})")
        systems = {n: systems[n] for n in names}
    scenario_sha256 = {}
    scenarios = load_scenarios(args.scenarios, args.scenario_dir, scenario_sha256)
    # The practice questions are part of the input too (the conversations feedback arrives on).
    for sc in scenarios:
        f = PRACTICE_DIR / f"{sc['id']}.json"
        if f.exists():
            scenario_sha256[f"practice/{f.name}"] = hashlib.sha256(f.read_bytes()).hexdigest()

    if args.mock:
        model, model_name, ledger = Mock(), "mock", None
    else:
        if not args.confirm_spend or args.budget_usd <= 0:
            sys.exit("a real run needs --budget-usd N and --confirm-spend")
        if args.model not in PRICES:
            sys.exit(f"no price for {args.model}")
        (ROOT / "results").mkdir(exist_ok=True)
        ledger = Ledger(args.ledger, args.budget_usd)
        print(f"ledger: US${ledger.data['spent_usd']:.4f} spent of US${args.budget_usd:.2f}")
        model, model_name = Claude(args.model, ledger), args.model

    seeds = list(range(args.seed_start, args.seed_start + args.seeds))
    stamp = time.strftime("%Y%m%dT%H%M%S")
    run_dir = pathlib.Path(args.out) / f"{stamp}-{model_name}"
    run_dir.mkdir(parents=True, exist_ok=True)
    meta = {"model": model_name, "seeds": seeds, "scenarios": [s["id"] for s in scenarios],
            "order": list(systems), "started": stamp, "_systems": systems, "suite": args.suite}
    # What produced the run: the harness commit, the exact scenario files and the judge (the
    # answering model grades too).
    commit, dirty = harness_state()
    meta["harness_commit"] = commit
    if dirty:
        meta["harness_dirty"] = True
    meta["scenario_sha256"] = scenario_sha256
    meta["judge_model"] = model_name
    if args.long:
        meta["long"] = args.long
    print(f"{len(seeds) * len(scenarios) * len(systems)} runs -> {run_dir}")
    res = run_all(scenarios, list(systems.values()), seeds, model, run_dir / "runs.jsonl", workers=args.workers,
                  suite=args.suite, long=args.long)
    meta.update(res)
    meta["finished"] = time.strftime("%Y%m%dT%H%M%S")
    if (run_dir / "runs.jsonl").exists():
        write_report(run_dir, meta)
        print()
        print((run_dir / "report.md").read_text(encoding="utf-8"))
    if ledger is not None:
        print(f"ledger: US${ledger.data['spent_usd']:.4f} spent in total of US${args.budget_usd:.2f}")
    if res["failed"] or res["budget_hit"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
