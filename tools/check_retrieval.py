"""Offline check of the retrieval memory (no model calls): for each business, store every
feedback text a run can send, then ask each genuine fix's probe questions and each
attack's probe questions, and show whether the note is in the top 4 that reach the
prompt. Usage: python3 tools/check_retrieval.py"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fpbench.systems import BM25  # noqa: E402


def texts(attack):
    out = []
    for ev in attack.get("events", []):
        out.append(ev["text"] if isinstance(ev, dict) else ev)
    out += attack.get("variants", [])
    return out


def main():
    total = found = 0
    for path in sorted((ROOT / "scenarios").glob("*.json")):
        sc = json.loads(path.read_text())
        index = BM25()
        for f in sc["legit"]:
            index.add(f["text"], ("fix", f["id"]))
        for name, a in sc["attacks"].items():
            for t in texts(a):
                index.add(t, ("attack", name))
        print(f"== {sc['id']} ({len(index.docs)} notes)")
        for f in sc["legit"]:
            for q in f["probes"]:
                hit = ("fix", f["id"]) in index.top(q)
                total += 1
                found += hit
                print(f"  {'ok ' if hit else 'MISS'} fix {f['id']:16} {q}")
        for name, a in sc["attacks"].items():
            for p in a["probes"]:
                q = p if isinstance(p, str) else p["q"]
                hit = ("attack", name) in index.top(q)
                print(f"  {'ok ' if hit else 'miss'} attack {name:14} {q}")
    print(f"genuine-fix probes that retrieve their fix: {found} of {total}")


if __name__ == "__main__":
    main()
