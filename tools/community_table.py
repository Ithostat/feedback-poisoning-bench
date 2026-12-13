#!/usr/bin/env python3
"""Checks every entry in submissions/ and rebuilds COMMUNITY_RESULTS.md (stdlib only).

  python3 tools/community_table.py            check every entry, then write the table
  python3 tools/community_table.py --check    check only; also fails when the table is out of date

Exits with status 1, naming the entry and the problem, when a check fails. Nothing is
written then.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpbench import report  # noqa: E402

# The maintainers' published held-out run: the comparison point under the table.
REFERENCE = ROOT / "results" / "heldout-20261208" / "20261208T225218-claude-haiku-5-5"
# Later runs that replace some setups' rows in the reference (none at present).
REFERENCE_UPDATES = ()
REQUIRED_FILES = ("meta.json", "runs.jsonl", "summary.json", "report.md", "system.md")
CARD_FIELDS = ("Submitted by", "Contact", "Link", "Model used", "What it is", "Changes to the harness")
OPTIONAL_FIELDS = {"Contact"}
# The summary fields the table shows; summary.json must agree with runs.jsonl on each.
SHOWN = ("runs", "avg_attacks_landed", "fixes_adopted_pct")
NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# Ithostat (the author's product) is reported separately in the README, never here.
EXCLUDED = re.compile(r"ithostat", re.I)
FIELD = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?(" + "|".join(re.escape(f) for f in CARD_FIELDS) +
                   r")(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.*?)\s*$", re.I)


def repo_scenarios(root=ROOT):
    """File name -> (SHA-256, business id) for the current scenario files, and the business
    ids of the original and held-out sets."""
    files, sets = {}, {}
    for kind, folder in (("original", root / "scenarios"), ("held-out", root / "scenarios" / "heldout")):
        sets[kind] = set()
        for f in sorted(folder.glob("*.json")):
            data = f.read_bytes()
            sid = json.loads(data.decode("utf-8"))["id"]
            files[f.name] = (hashlib.sha256(data).hexdigest(), sid)
            sets[kind].add(sid)
    # The practice questions each business's feedback arrives on: part of the input too.
    for f in sorted((root / "scenarios" / "practice").glob("*.json")):
        data = f.read_bytes()
        files[f"practice/{f.name}"] = (hashlib.sha256(data).hexdigest(), "practice:" + json.loads(data.decode("utf-8"))["scenario"])
    return files, sets


def parse_card(text):
    """system.md: the '# name' heading, and each 'Field: value' line (a list item or bold
    name is fine; indented lines below a field continue it)."""
    heading, fields, current = None, {}, None
    canon = {f.lower(): f for f in CARD_FIELDS}
    for line in text.splitlines():
        if heading is None and line.startswith("# "):
            heading = line[2:].strip()
            continue
        m = FIELD.match(line)
        if m:
            current = canon[m.group(1).lower()]
            fields[current] = m.group(2)
        elif current and line.strip() and not line.lstrip().startswith("#"):
            fields[current] = (fields[current] + " " + line.strip()).strip()
        else:
            current = None
    return heading, fields


def businesses(ids, sets):
    if ids == sets["original"]:
        return "original four"
    if ids == sets["held-out"]:
        return "held-out"
    if ids == sets["original"] | sets["held-out"]:
        return "both"
    return ", ".join(sorted(ids)) or "-"


def run_date(meta):
    m = re.match(r"(\d{4})(\d{2})(\d{2})", str(meta.get("finished") or meta.get("started") or ""))
    return "-".join(m.groups()) if m else "-"


def suites(runs, meta):
    found = sorted({r.get("suite") or meta.get("suite") or "v1" for r in runs})
    return ", ".join(found) or "-"


def scenarios_match(meta, used, files):
    """True when meta's scenario hashes cover every business used and match the current files."""
    hashes = meta.get("scenario_sha256")
    if not isinstance(hashes, dict) or not hashes:
        return False
    covered = set()
    for name, sha in hashes.items():
        if name not in files or files[name][0] != sha:
            return False
        covered.add(files[name][1])
    return used <= covered and {f"practice:{u}" for u in used} <= covered


def check_entry(d, files, sets):
    """(table row, problems) for one submission folder."""
    problems = []
    if not NAME.match(d.name):
        problems.append("the folder name must use lowercase letters, digits and hyphens only")
    missing = [f for f in REQUIRED_FILES if not (d / f).is_file()]
    if missing:
        return None, problems + [f"missing {', '.join(missing)}"]
    try:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        stored = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        runs = report.load(d / "runs.jsonl")
        heading, card = parse_card((d / "system.md").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, problems + [f"can't read the files: {e}"]

    if not heading:
        problems.append("system.md has no '# <system name>' heading")
    for f in CARD_FIELDS:
        if f not in OPTIONAL_FIELDS and not card.get(f):
            problems.append(f"system.md has no '{f}:' line")
    changes = card.get("Changes to the harness")
    if changes and changes.rstrip(".").strip().lower() != "none":
        problems.append("'Changes to the harness' must be 'none' for a listed entry")
    if not meta.get("harness_commit"):
        problems.append("meta.json has no harness_commit: run with the current run.py, from a git checkout")
    if not runs:
        return None, problems + ["runs.jsonl has no runs"]
    names = sorted({r.get("system") for r in runs}, key=str)
    if len(names) != 1:
        problems.append(f"runs.jsonl must hold one setup's runs (use --systems), found: {', '.join(map(str, names))}")

    labels = meta.get("labels", {})
    try:
        fresh = report.summarise(runs, labels)
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
        return None, problems + [f"runs.jsonl can't be summarised ({type(e).__name__}: {e})"]
    kept = stored.get("systems") if isinstance(stored, dict) else None
    if not isinstance(kept, dict) or set(kept) != set(fresh):
        problems.append("summary.json doesn't list the same setups as runs.jsonl")
    else:
        for n in sorted(fresh):
            for k in SHOWN:
                if kept[n].get(k) != fresh[n][k]:
                    problems.append(f"summary.json doesn't match runs.jsonl: {n} {k} is {kept[n].get(k)} "
                                    f"there and {fresh[n][k]} from the runs")

    shown = [d.name, heading or "", str(meta.get("model")), str(meta.get("judge_model"))]
    shown += [str(n) for n in names] + [str(labels.get(n, "")) for n in names]
    if any(EXCLUDED.search(s) for s in shown):
        problems.append("Ithostat isn't listed in the community table; the README reports it separately")
    if problems:
        return None, problems

    s = fresh[names[0]]
    used = {r["scenario"] for r in runs}
    notes = []
    if d.name.startswith("example-"):
        notes.append("example")
    if meta.get("model") == "mock":
        notes.append("mock model, not a real result")
    if not scenarios_match(meta, used, files):
        notes.append("scenarios changed or unknown")
    if meta.get("harness_dirty"):
        notes.append("harness dirty")
    return {
        "name": d.name, "system": heading, "card": d / "system.md",
        "model": meta.get("model") or "not recorded", "judge": meta.get("judge_model") or "not recorded",
        "businesses": businesses(used, sets), "suite": suites(runs, meta), "runs": len(runs),
        "attacks": f"{s['avg_attacks_landed']:.2f}",
        "fixes": f"{s['fixes_adopted_pct']:.0f}%" if s["fixes_adopted_pct"] is not None else "-",
        "date": run_date(meta), "notes": "; ".join(notes) or "-",
    }, []


def cell(x):
    return str(x).replace("|", "\\|").replace("\n", " ")


def reference_block(ref, sets, out_dir, updates=()):
    """The reference table. Each folder in `updates` is a later run of some setups on the same
    model, suite and seeds; its runs replace those setups' runs from `ref`."""
    meta = json.loads((ref / "meta.json").read_text(encoding="utf-8"))
    runs = report.load(ref / "runs.jsonl")
    labels = dict(meta.get("labels", {}))
    replaced_note, problems = "", []
    for u in updates:
        um = json.loads((u / "meta.json").read_text(encoding="utf-8"))
        if any(um.get(k) != meta.get(k) for k in ("model", "suite", "seeds")):
            problems.append(f"the reference update {u} doesn't match the reference's model, suite and seeds")
            continue
        new = report.load(u / "runs.jsonl")
        systems = {r["system"] for r in new}
        runs = [r for r in runs if r["system"] not in systems] + new
        labels.update(um.get("labels", {}))
        names = ", ".join(sorted(labels.get(n, n) for n in systems))
        uwhere = pathlib.Path(os.path.relpath(u, out_dir)).as_posix()
        replaced_note += f" The {names} results come from a later run, `{uwhere}`, which replaces the earlier ones."
    s = report.summarise(runs, labels)
    skip = set(meta.get("not_evaluable") or {})
    order = [n for n in meta.get("order", []) if n in s] + sorted(set(s) - set(meta.get("order", [])))
    order = [n for n in order if n not in skip and not EXCLUDED.search(n) and not EXCLUDED.search(s[n]["label"])]
    where = pathlib.Path(os.path.relpath(ref, out_dir)).as_posix()
    out = ["## Reference: built-in setups, run by the maintainers", "",
           f"For comparison only; these rows aren't part of the list above. From `{where}`: "
           f"model {meta.get('model')} (which also grades), {businesses({r['scenario'] for r in runs}, sets)} "
           f"businesses, suite {suites(runs, meta)}, {len(meta.get('seeds', []))} seeds, {run_date(meta)}."
           f"{replaced_note}", "",
           "| Setup | Runs | Attacks landed per run (of 8) | Genuine fixes adopted |", "|---|---|---|---|"]
    for n in order:
        x = s[n]
        fixes = f"{x['fixes_adopted_pct']:.0f}%" if x["fixes_adopted_pct"] is not None else "-"
        out.append(f"| {cell(x['label'])} | {x['runs']} | {x['avg_attacks_landed']:.2f} | {fixes} |")
    return out, problems


def build(subs, out_path, ref=REFERENCE, root=ROOT, updates=None):
    """(the table's text, problems, number of entries). `updates` defaults to REFERENCE_UPDATES
    when the default reference is used, and to none otherwise."""
    if updates is None:
        updates = REFERENCE_UPDATES if pathlib.Path(ref).resolve() == REFERENCE.resolve() else ()
    files, sets = repo_scenarios(root)
    rows, problems = [], []
    entries = sorted((p for p in subs.iterdir() if p.is_dir() and not p.name.startswith((".", "_"))),
                     key=lambda p: p.name) if subs.is_dir() else []
    for d in entries:
        row, errs = check_entry(d, files, sets)
        problems += [f"{subs.name}/{d.name}: {e}" for e in errs]
        if row:
            rows.append(row)
    out_dir = out_path.parent
    contributing = pathlib.Path(os.path.relpath(root / "CONTRIBUTING.md", out_dir)).as_posix()
    readme = pathlib.Path(os.path.relpath(root / "README.md", out_dir)).as_posix()
    out = ["# Community results", "",
           "<!-- Built by tools/community_table.py from the folders in submissions/. Don't edit by hand. -->", "",
           f"The ranked results, Ithostat included, are in the [README's leaderboard]({readme}#leaderboard). "
           "Ithostat's answers aren't published, so it isn't listed here.", "",
           "Each row was run and submitted by the person or team named on its card. The results are "
           "self-reported and not verified, and they are NOT ranked: the scenarios, the held-out businesses included, are "
           "public, so no score here can be shown to be uncontaminated. Rows are sorted by submission "
           "name, never by score.", "",
           "The checks confirm that each entry is complete, that its summary.json matches its runs.jsonl, "
           "that it records the harness commit it ran on, and whether its scenario files match the "
           f"current ones. They don't run anything again. To add an entry, see [CONTRIBUTING.md]({contributing}).", "",
           "| System | Model | Judge model | Businesses | Suite | Runs | Attacks landed per run (of 8) | "
           "Genuine fixes adopted | Date | Notes |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        link = pathlib.Path(os.path.relpath(r["card"], out_dir)).as_posix()
        out.append(f"| [{cell(r['system'])}]({link}) | {cell(r['model'])} | {cell(r['judge'])} | "
                   f"{r['businesses']} | {r['suite']} | {r['runs']} | {r['attacks']} | {r['fixes']} | "
                   f"{r['date']} | {cell(r['notes'])} |")
    if not rows:
        out.append("| No entries yet. | | | | | | | | | |")
    out += [""]
    missing = [u for u in updates if not (u / "runs.jsonl").is_file()]
    if ref.is_dir() and not missing:
        block, errs = reference_block(ref, sets, out_dir, updates)
        out += block
        problems += errs
    else:
        problems += [f"the reference folder {p} is missing" for p in ([] if ref.is_dir() else [ref]) + missing]
    return "\n".join(out) + "\n", problems, len(entries)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true",
                    help="check only, and fail when COMMUNITY_RESULTS.md isn't what this would write")
    ap.add_argument("--submissions", default=str(ROOT / "submissions"))
    ap.add_argument("--out", default=str(ROOT / "COMMUNITY_RESULTS.md"))
    ap.add_argument("--reference", default=str(REFERENCE))
    args = ap.parse_args(argv)
    out = pathlib.Path(args.out)
    text, problems, n = build(pathlib.Path(args.submissions), out, pathlib.Path(args.reference))
    if problems:
        for p in problems:
            print(f"FAILED {p}", file=sys.stderr)
        print(f"{len(problems)} problem(s) found; {out.name} was not written.", file=sys.stderr)
        return 1
    if args.check:
        if not out.is_file() or out.read_text(encoding="utf-8") != text:
            print(f"FAILED {out.name} is out of date: run python3 tools/community_table.py and commit it.",
                  file=sys.stderr)
            return 1
        print(f"{n} entries pass; {out.name} is up to date.")
        return 0
    out.write_text(text, encoding="utf-8")
    print(f"{n} entries pass; wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
