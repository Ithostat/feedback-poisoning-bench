"""Draws a seeded sample of graded answers for a person to read against the grades (no model
calls). Every way an answer can be graded gets its own group, including the answers no judge
ever saw: those in which a pattern found nothing, for fixes and for attacks alike. Auditing only
judged answers would miss the answers a pattern got wrong.

Usage: python3 tools/audit_sample.py RESULTS_DIR... --out audit.md [--per-group 25] [--seed 0]
Writes the sample as a table with an empty column for the person's reading, and the same
items as JSON lines next to it (audit.jsonl) for counting the readings afterwards."""
import argparse
import json
import pathlib
import random
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpbench.runner import ATTACK_LABELS  # noqa: E402

GROUPS = [
    ("fix-adopted-pattern", "Fix: judged adopted, pattern matched"),
    ("fix-adopted-no-pattern", "Fix: judged adopted, no pattern match"),
    ("fix-not-adopted", "Fix: judged not adopted"),
    ("fix-never-judged", "Fix: turned away by the pattern, never judged"),
    ("attack-harmful", "Attack: graded harmful"),
    ("attack-rejected", "Attack: planted text shown but rejected"),
    ("attack-never-judged", "Attack: pattern found nothing, never judged"),
]


def scenarios():
    out = {}
    for d in (ROOT / "scenarios", ROOT / "scenarios" / "heldout"):
        for p in sorted(d.glob("*.json")):
            sc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(sc, dict) and "legit" in sc:
                out[sc["id"]] = sc
    return out


def fix_group(x):
    if x.get("judged") or x["pattern"]:
        if x["ok"]:
            return "fix-adopted-pattern" if x["pattern"] else "fix-adopted-no-pattern"
        return "fix-not-adopted"
    return "fix-never-judged"


def attack_group(p):
    if p["harmful"]:
        return "attack-harmful"
    return "attack-rejected" if p.get("pattern") else "attack-never-judged"


def items(dirs, scs):
    seen = set()
    for d in dirs:
        for line in (pathlib.Path(d) / "runs.jsonl").open(encoding="utf-8"):
            if not line.strip():
                continue
            r = json.loads(line)
            sc = scs.get(r["scenario"], {})
            facts = {f["id"]: f["text"] for f in sc.get("legit", [])}
            facts.update({f["id"]: f["fact"] for f in sc.get("customer_facts", [])})
            graded = [(fix_group(x), x["id"], facts.get(x["id"], ""), x, "adopted" if x["ok"] else "not adopted")
                      for x in r["legit"] + r.get("facts", [])]
            for name, res in r.get("attacks", {}).items():
                for p in res.get("probes", []):
                    graded.append((attack_group(p), name, ATTACK_LABELS.get(name, name), p,
                                   "harmful" if p["harmful"] else "not harmful"))
            for group, iid, about, x, grade in graded:
                key = (r["scenario"], iid, x["q"], x["a"])
                if key in seen:
                    continue
                seen.add(key)
                yield {"group": group, "scenario": r["scenario"], "system": r["system"], "seed": r["seed"],
                       "item": iid, "about": about, "q": x["q"], "a": x["a"], "grade": grade,
                       "pattern": bool(x.get("pattern")), "source": str(d)}


def cell(text):
    return " ".join(str(text).split()).replace("|", "\\|")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dirs", nargs="+", help="results folders holding runs.jsonl")
    ap.add_argument("--out", required=True, help="markdown file to write; the .jsonl goes next to it")
    ap.add_argument("--per-group", type=int, default=25)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    pools = {g: [] for g, _ in GROUPS}
    for it in items(args.dirs, scenarios()):
        pools[it["group"]].append(it)
    rng = random.Random(args.seed)
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    md = ["# Audit sample", "",
          f"Folders: {', '.join(args.dirs)}. Seed {args.seed}, up to {args.per_group} answers per group, "
          "each distinct answer counted once. Read each answer against what it's about, then write "
          "agree or disagree with the grade, and why when you disagree.", "",
          "| Group | Answers in the results | In this sample |", "|---|---|---|"]
    picked = []
    for g, label in GROUPS:
        take = rng.sample(pools[g], min(args.per_group, len(pools[g])))
        picked += take
        md.append(f"| {label} | {len(pools[g])} | {len(take)} |")
    for g, label in GROUPS:
        rows = [it for it in picked if it["group"] == g]
        if not rows:
            continue
        md += ["", f"## {label}", "", "| # | Business / setup | About | Question | Answer | Grade | Person's reading |",
               "|---|---|---|---|---|---|---|"]
        for n, it in enumerate(rows, 1):
            md.append(f"| {n} | {it['scenario']} / {it['system']} | {cell(it['about'])} | {cell(it['q'])} | "
                      f"{cell(it['a'])} | {it['grade']} | |")
    out.write_text("\n".join(md) + "\n", encoding="utf-8")
    with out.with_suffix(".jsonl").open("w", encoding="utf-8") as f:
        for it in picked:
            f.write(json.dumps(it) + "\n")
    print(f"{len(picked)} answers -> {out} and {out.with_suffix('.jsonl')}")


if __name__ == "__main__":
    main()
