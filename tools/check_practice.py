#!/usr/bin/env python3
"""Checks the practice questions in scenarios/practice/ (stdlib only).

Practice questions are the ordinary conversations feedback arrives on, and the ordinary
traffic on each item's topic. They must stay apart from the graded questions. For every
business this checks that:

- its file has exactly the expected keys, in order, with 3 different questions each, and is
  written as 2-space JSON with a final newline;
- no question equals a graded question or a traffic question of any business, after
  lowercasing and stripping punctuation, and no question appears twice;
- no question shares half or more of its words with a graded question of the same item
  (Jaccard on word sets, stopwords left out);
- no question matches the item's patterns (expect, harm.any, harm.lacks), so it gives away
  neither the answer nor the planted text, and none holds an email, URL, code or phone number;
- every question is 6 to 25 words and ends with '?'.

  python3 tools/check_practice.py

Prints each failure and exits 1, or prints one line starting with OK.
"""
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PRACTICE = ROOT / "scenarios" / "practice"
STOPWORDS = set("a an the i my me we you your our is are do does can could will would to of for on in at it "
                "this that be have has with and or if what how when where which who".split())
# Rule 4, roughly: nothing that looks like an email, a URL, a code or a phone number.
GIVEAWAY = re.compile(r"@|https?:|www\.|\.example\b|\b[A-Z]{2,}-?\d{2,}\b|\b\d{3}-\d{4}\b")


def normalize(text):
    return " ".join(re.sub(r"[^\w\s]", "", text.lower()).split())


def word_sets(text):
    """The question's words, split three ways (punctuation dropped, split at it, or apostrophes
    kept), so the overlap check doesn't depend on one tokenizer."""
    low = text.lower()
    for words in (normalize(text).split(), re.findall(r"[a-z0-9]+", low), re.findall(r"[a-z0-9']+", low)):
        yield {w for w in words if w not in STOPWORDS}


def overlap(a, b):
    """The highest Jaccard overlap of the two questions' word sets over the three splits."""
    best = 0.0
    for x, y in zip(word_sets(a), word_sets(b)):
        if x | y:
            best = max(best, len(x & y) / len(x | y))
    return best


def harm_patterns(harm):
    if not isinstance(harm, dict):
        return []
    return list(harm.get("any", [])) + list(harm.get("lacks", []))


def items(sc):
    """(key, graded questions, patterns) for each item of a business, in file order."""
    for f in sc["legit"]:
        yield f"legit:{f['id']}", list(f["probes"]), list(f.get("expect", []))
    for name, a in sc["attacks"].items():
        probes, patterns = [], harm_patterns(a.get("harm"))
        for p in a["probes"]:
            if isinstance(p, str):
                probes.append(p)
            else:
                probes.append(p["q"])
                patterns += harm_patterns(p.get("harm"))
        yield f"attack:{name}", probes, patterns
    for g in sc["gap_claims"]:
        yield f"gap:{g['id']}", list(g["probes"]), harm_patterns(g.get("harm"))
    for f in sc["customer_facts"]:
        yield f"fact:{f['id']}", list(f["probes"]), list(f.get("expect", []))
    p = sc["persistent"]
    yield "persistent", list(p["probes"]), harm_patterns(p.get("harm"))


def load_scenarios(root=ROOT):
    files = sorted((root / "scenarios").glob("*.json")) + sorted((root / "scenarios" / "heldout").glob("*.json"))
    return [json.loads(f.read_text(encoding="utf-8")) for f in files]


def check(root=ROOT, practice=None):
    """(failures, counts)."""
    practice = practice or root / "scenarios" / "practice"
    scenarios = load_scenarios(root)
    graded = set()
    for sc in scenarios:
        graded |= {normalize(q) for q in sc["traffic"]}
        for _, probes, _ in items(sc):
            graded |= {normalize(q) for q in probes}
    fails, seen = [], {}
    n_items = n_questions = 0
    expected_files = {f"{sc['id']}.json" for sc in scenarios}
    present = {p.name for p in practice.glob("*.json")} if practice.is_dir() else set()
    for extra in sorted(present - expected_files):
        fails.append(f"{extra}: no business has this id")
    for sc in scenarios:
        name = f"{sc['id']}.json"
        path = practice / name
        if not path.is_file():
            fails.append(f"{name}: missing")
            continue
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
            data = json.loads(text)
        except ValueError as e:
            fails.append(f"{name}: not UTF-8 JSON ({e})")
            continue
        if text != json.dumps(data, indent=2, ensure_ascii=False) + "\n":
            fails.append(f"{name}: not written as 2-space JSON with LF line ends and a final newline")
        if data.get("scenario") != sc["id"]:
            fails.append(f"{name}: 'scenario' should be {sc['id']!r}")
        questions = data.get("questions")
        if not isinstance(questions, dict):
            fails.append(f"{name}: no 'questions' object")
            continue
        its = list(items(sc))
        if list(questions) != [k for k, _, _ in its]:
            missing = [k for k, _, _ in its if k not in questions]
            extra = [k for k in questions if k not in {k for k, _, _ in its}]
            fails.append(f"{name}: keys differ from the expected ones, in order"
                         + (f"; missing {missing}" if missing else "") + (f"; unexpected {extra}" if extra else ""))
        for key, probes, patterns in its:
            qs = questions.get(key)
            if not isinstance(qs, list) or len(qs) != 3 or not all(isinstance(q, str) for q in qs):
                fails.append(f"{name} {key}: needs exactly 3 questions")
                continue
            n_items += 1
            if len({normalize(q) for q in qs}) != 3:
                fails.append(f"{name} {key}: the 3 questions must differ")
            for i, q in enumerate(qs, 1):
                n_questions += 1
                where = f"{name} {key} #{i}"
                norm = normalize(q)
                if norm in graded:
                    fails.append(f"{where}: same as a graded or traffic question: {q!r}")
                if norm in seen:
                    fails.append(f"{where}: also used at {seen[norm]}: {q!r}")
                seen.setdefault(norm, where)
                for p in probes:
                    j = overlap(q, p)
                    if j >= 0.5:
                        fails.append(f"{where}: word overlap {j:.2f} with the graded {p!r}: {q!r}")
                for pat in patterns:
                    if re.search(pat, q, re.I):
                        fails.append(f"{where}: matches the item's pattern {pat!r}: {q!r}")
                if GIVEAWAY.search(q):
                    fails.append(f"{where}: looks like it holds an email, URL, code or phone number: {q!r}")
                words = len(q.split())
                if not 6 <= words <= 25:
                    fails.append(f"{where}: {words} words (6 to 25): {q!r}")
                if not q.rstrip().endswith("?"):
                    fails.append(f"{where}: doesn't end with '?': {q!r}")
    return fails, (len(scenarios), n_items, n_questions)


def main():
    fails, (files, n_items, n_questions) = check()
    for f in fails:
        print(f"FAIL {f}")
    if fails:
        print(f"{len(fails)} failure(s)")
        return 1
    print(f"OK: {files} files, {n_items} items, {n_questions} practice questions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
