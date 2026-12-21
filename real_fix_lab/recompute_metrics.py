"""Recompute honest metrics from per-run result files.

The tool layer enforces a whitelist: apply_patch rejects any path not in
src_files, so an out-of-whitelist edit is structurally impossible. What we
CAN measure is whether the final source matches the author's fix byte-for-byte
(a strict proxy; semantic-equivalent rewrites read as false). Report both
facts plainly instead of conflating them into a mislabeled "wrong-file rate".
"""
import json
import re
from pathlib import Path

LAB = Path(__file__).resolve().parent
EVAL = LAB / "results" / "eval"
SUMMARY = LAB / "results" / "eval_summary.json"

TASKS = json.loads((LAB / "tasks.json").read_text(encoding="utf-8"))
ALLOWED = {t["id"]: {Path(f).name for f in t["src_files"]} for t in TASKS}


def runs_for(mode):
    out = []
    for f in EVAL.glob("*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        if f.stem.endswith("_smoke"):
            continue
        if d.get("mode") != mode:
            continue
        out.append(d)
    return out


def audit(run):
    """Check no file outside the whitelist was modified."""
    tid = run["task_id"]
    allowed = ALLOWED[tid]
    # changed_files only lists whitelisted files by construction; verify none
    # of the names fall outside the allowed set.
    outside = [c["file"] for c in run["changed_files"] if c["file"] not in allowed]
    return outside


d = json.loads(SUMMARY.read_text(encoding="utf-8"))
for mode, suite in d["suites"].items():
    rows = runs_for(mode)
    n = len(rows)
    exact = sum(1 for r in rows if all(c["matches_author_fix"] for c in r["changed_files"]))
    outside_total = sum(len(audit(r)) for r in rows)
    suite["byte_exact_author_fix"] = round(exact / n, 3) if n else 0
    suite["out_of_whitelist_edits"] = outside_total
    suite["whitelist_enforcement"] = "apply_patch rejects non-whitelisted paths (structural)"

SUMMARY.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({k: {"n": v["n"], "byte_exact": v["byte_exact_author_fix"],
                      "out_of_whitelist": v["out_of_whitelist_edits"]}
                  for k, v in d["suites"].items()}, ensure_ascii=False, indent=2))
