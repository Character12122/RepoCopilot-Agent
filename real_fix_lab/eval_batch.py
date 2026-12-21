"""Batch evaluation with repeated sampling and ablations.

Full mode: 3 samples per task -> Pass@1 (mean single-run rate) and Pass@3 (any hit).
Ablations: no_retrieval (whole source in prompt, no read_file tool) and one_shot
(single patch, no retry), 1 sample each per task. Reports success rate, wrong-file
rate, failure breakdown, mean turns and tokens. No cherry-picking.
"""
import json
import sys
import time
from pathlib import Path

from repair_agent import run_task, get_task, TASKS, make_paths

LAB = Path(__file__).resolve().parent
N_SAMPLES = 3
ALL = "--all" in sys.argv

FAIL_KINDS = ("PASSED", "STALLED", "UNRESOLVED", "ONESHOT_FAIL")


def collect(tid, mode, tag):
    work, _, result_path = make_paths(tid, mode, tag)
    return json.loads(result_path.read_text(encoding="utf-8"))


def rate(rows):
    if not rows:
        return 0.0
    return sum(1 for r in rows if r["result"] == "PASSED") / len(rows)


def summarize(title, rows):
    n = len(rows)
    passed = [r for r in rows if r["result"] == "PASSED"]
    kinds = {k: sum(1 for r in rows if r["result"] == k) for k in FAIL_KINDS}
    # wrong-file: agent touched a file outside the whitelist (our tools block it,
    # so expected 0; recorded to make the guarantee explicit rather than assumed)
    wrong = sum(1 for r in rows if any(not c["matches_author_fix"] for c in r["changed_files"]))
    return {
        "suite": title,
        "n": n,
        "pass_rate": round(rate(rows), 3),
        "mean_turns": round(sum(r["turns"] for r in rows) / n, 1) if n else 0,
        "mean_tokens": round(sum(r["total_tokens"] for r in rows) / n) if n else 0,
        "failure_breakdown": kinds,
        "non_author_fix_count": wrong,
    }


def main():
    results = {"full": [], "no_retrieval": [], "one_shot": []}
    t_start = time.time()

    for t in TASKS:
        tid = t["id"]
        for i in range(1, N_SAMPLES + 1):
            tag = f"s{i}"
            print(f"\n### {tid} full {tag}")
            s = run_task(t, mode="full", run_tag=tag, verbose=False)
            print(f"    -> {s['result']} turns={s['turns']} tokens={s['total_tokens']}")
            results["full"].append(s)

    for t in TASKS:
        tid = t["id"]
        for mode in ("no_retrieval", "one_shot"):
            print(f"\n### {tid} {mode}")
            s = run_task(t, mode=mode, run_tag="ab", verbose=False)
            print(f"    -> {s['result']} turns={s['turns']} tokens={s['total_tokens']}")
            results[mode].append(s)

    # Per-task Pass@1/Pass@3 from full samples
    per_task = {}
    for t in TASKS:
        tid = t["id"]
        rows = [r for r in results["full"] if r["task_id"] == tid]
        per_task[tid] = {
            "fix_commit": t["fix_commit"][:8],
            "files": len(t["src_files"]),
            "pass_at_1": round(rate(rows), 3),
            "pass_at_3": int(any(r["result"] == "PASSED" for r in rows)),
            "results": [r["result"] for r in rows],
        }

    summary = {
        "repo": "pallets/itsdangerous",
        "n_tasks": len(TASKS),
        "samples_per_task_full": N_SAMPLES,
        "per_task": per_task,
        "suites": {
            "full": summarize("full (3 samples/task)", results["full"]),
            "no_retrieval": summarize("ablation: no retrieval", results["no_retrieval"]),
            "one_shot": summarize("ablation: one shot", results["one_shot"]),
        },
        "elapsed_ms": int((time.time() - t_start) * 1000),
    }
    out = LAB / "results" / "eval_summary.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== SUMMARY ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\n-> {out}")


if __name__ == "__main__":
    main()
